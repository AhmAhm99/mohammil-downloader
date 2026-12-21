import dataclasses
import time

import pytest

from app.config import load_settings
from app.errors import DownloadCancelled, classify
from app.formats import build_options, parse_option, ydl_options
from app.manager import DownloadManager
from app.security import InvalidURL, validate_url
from app.store import Store


# ---------- الروابط ----------
@pytest.mark.parametrize("url", [
    "ftp://example.com/a", "file:///etc/passwd", "javascript:alert(1)", "http://",
    "http://user:pw@example.com/", "http://127.0.0.1/x", "http://169.254.169.254/latest",
    "http://[::1]/", "http://10.0.0.5/a", "", "x" * 3000,
])
def test_invalid_urls_rejected(url):
    with pytest.raises(InvalidURL):
        validate_url(url)


def test_private_allowed_only_when_enabled():
    assert validate_url("http://127.0.0.1:9/x", allow_private=True)


# ---------- الصيغ ----------
INFO = {
    "duration": 100,
    "formats": [
        {"vcodec": "avc1", "acodec": "none", "height": 1080, "filesize": 50_000_000},
        {"vcodec": "avc1", "acodec": "none", "height": 720, "tbr": 2000},
        {"vcodec": "vp9", "acodec": "none", "height": 360, "filesize_approx": 5_000_000},
        {"vcodec": "none", "acodec": "mp4a", "filesize": 2_000_000},
    ],
}


def test_build_options_lists_video_and_audio():
    opts = {o["id"]: o for o in build_options(INFO)}
    assert opts["v1080"]["estimated_size"] == 52_000_000
    assert opts["v720"]["estimated_size"] == int(2000 * 1000 / 8 * 100) + 2_000_000
    assert "v2160" not in opts  # أعلى من المتاح
    assert opts["a_mp3_320"]["estimated_size"] == 4_000_000
    assert {"a_mp3_128", "a_mp3_256", "a_m4a"} <= set(opts)


def test_option_validation():
    assert parse_option("v1080")["height"] == 1080
    for bad in ("", "v10", "v99999", "a_mp3_999", "best", "v1080; rm -rf /"):
        with pytest.raises(ValueError):
            parse_option(bad)


def test_ydl_options():
    v = ydl_options("v1080", "h264")
    assert "height<=1080" in v["format"] and "avc1" in v["format"]
    assert v["merge_output_format"].startswith("mp4")
    a = ydl_options("a_mp3_256")
    assert a["postprocessors"][0]["preferredcodec"] == "mp3"
    assert a["postprocessors"][0]["preferredquality"] == "256"


def test_classify_errors():
    assert classify(RuntimeError("ERROR: Unsupported URL: x"))[1] is True
    assert classify(RuntimeError("Connection reset by peer"))[1] is False
    msg, perm = classify(RuntimeError("\x1b[0;31mERROR:\x1b[0m Private video"))
    assert perm and "خاص" in msg


# ---------- المدير والطابور ----------
def _wait(store, job_id, statuses, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        job = store.get(job_id)
        if job["status"] in statuses:
            return job
        time.sleep(0.05)
    raise AssertionError(f"timeout, last={store.get(job_id)}")


@pytest.fixture
def env(tmp_path):
    s = dataclasses.replace(load_settings(), data_dir=tmp_path, backoff_base=0.0, max_attempts=3)
    s.ensure_dirs()
    store = Store(s.db_path)
    made = []

    def make(fn):
        m = DownloadManager(store, s, fn)
        m.start()
        made.append(m)
        return m

    yield s, store, make
    for m in made:
        m.stop()


def test_success_cleans_tmp(env):
    s, store, make = env

    def ok(url, opt, out, tmp, on_progress, is_cancelled, settings):
        out.mkdir(parents=True, exist_ok=True)
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "x.part").write_bytes(b"1")
        on_progress(50, 1000, 3, "downloading")
        f = out / "v.mp4"
        f.write_bytes(b"data")
        return f

    job = make(ok).submit("https://example.com/v", "v720", "t", None)
    done = _wait(store, job["id"], {"completed", "failed"})
    assert done["status"] == "completed" and done["filesize"] == 4 and done["progress"] == 100
    assert not (s.tmp_dir / job["id"]).exists()


def test_transient_error_retries_then_succeeds(env):
    _, store, make = env
    calls = {"n": 0}

    def flaky(url, opt, out, tmp, on_progress, is_cancelled, settings):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("Connection reset by peer")
        out.mkdir(parents=True, exist_ok=True)
        f = out / "a.mp3"
        f.write_bytes(b"x")
        return f

    job = make(flaky).submit("https://example.com/v", "a_mp3_128", None, None)
    done = _wait(store, job["id"], {"completed", "failed"})
    assert done["status"] == "completed" and done["attempts"] == 3


def test_permanent_error_fails_without_retry(env):
    _, store, make = env
    calls = {"n": 0}

    def bad(*args):
        calls["n"] += 1
        raise RuntimeError("ERROR: Unsupported URL: https://example.com/v")

    job = make(bad).submit("https://example.com/v", "v720", None, None)
    done = _wait(store, job["id"], {"failed"})
    assert calls["n"] == 1 and "غير مدعوم" in done["error"]


def test_retry_after_failure(env):
    _, store, make = env
    state = {"fail": True}

    def fn(url, opt, out, tmp, on_progress, is_cancelled, settings):
        if state["fail"]:
            raise RuntimeError("Unsupported URL")
        out.mkdir(parents=True, exist_ok=True)
        f = out / "ok.mp4"
        f.write_bytes(b"1")
        return f

    m = make(fn)
    job = m.submit("https://example.com/v", "v720", None, None)
    _wait(store, job["id"], {"failed"})
    state["fail"] = False
    assert m.retry(job["id"])
    assert _wait(store, job["id"], {"completed"})["status"] == "completed"


def test_cancel_running_job_cleans_files(env):
    s, store, make = env

    def slow(url, opt, out, tmp, on_progress, is_cancelled, settings):
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "big.part").write_bytes(b"1")
        for _ in range(400):
            on_progress(10, 1, 1, "downloading")  # يرفع DownloadCancelled عند الإلغاء
            time.sleep(0.02)
        raise DownloadCancelled()

    m = make(slow)
    job = m.submit("https://example.com/v", "v720", None, None)
    _wait(store, job["id"], {"downloading"})
    time.sleep(0.2)
    assert m.cancel(job["id"])
    _wait(store, job["id"], {"cancelled"})
    assert not (s.tmp_dir / job["id"]).exists()
    assert m.remove(job["id"]) and store.get(job["id"]) is None


def test_unfinished_jobs_requeued_on_restart(env):
    s, store, make = env
    job = store.create("https://example.com/v", "v720", None, None)
    store.update(job["id"], status="downloading")  # كأن الخادم أُغلق أثناء التحميل

    def ok(url, opt, out, tmp, on_progress, is_cancelled, settings):
        out.mkdir(parents=True, exist_ok=True)
        f = out / "r.mp4"
        f.write_bytes(b"1")
        return f

    make(ok)
    assert _wait(store, job["id"], {"completed"})["status"] == "completed"
