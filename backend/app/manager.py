"""مدير الطوابير: عمال متوازيون، إعادة محاولة بتراجع أسي، إلغاء، تنظيف الملفات المؤقتة."""
from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .config import Settings
from .errors import DownloadCancelled, classify
from .store import ACTIVE, Store

log = logging.getLogger("downloader")


class DownloadManager:
    def __init__(self, store: Store, settings: Settings, download_fn: Callable | None = None):
        if download_fn is None:
            from .downloader import download as download_fn
        self.store = store
        self.settings = settings
        self._download = download_fn
        self._queue: queue.Queue[str] = queue.Queue()
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # ---------- دورة الحياة ----------
    def start(self) -> None:
        self.settings.ensure_dirs()
        # مهام لم تكتمل قبل إعادة التشغيل تعود للطابور وتستأنف من ملفات .part
        for job in self.store.by_status(ACTIVE):
            self.store.update(job["id"], status="queued", speed=None, eta=None)
            self._queue.put(job["id"])
        for i in range(self.settings.max_concurrent):
            self._spawn(self._worker, f"worker-{i}")
        self._spawn(self._janitor, "janitor")

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)

    def _spawn(self, target: Callable, name: str) -> None:
        t = threading.Thread(target=target, name=name, daemon=True)
        t.start()
        self._threads.append(t)

    # ---------- واجهة المدير ----------
    def submit(self, url: str, option_id: str, title: str | None, thumbnail: str | None) -> dict:
        job = self.store.create(url, option_id, title, thumbnail)
        self._queue.put(job["id"])
        return job

    def retry(self, job_id: str) -> bool:
        ok = self.store.update_if(
            job_id, ("failed", "cancelled", "expired"),
            status="queued", error=None, attempts=0, filename=None, filesize=None,
            speed=None, eta=None,
        )
        if ok:
            with self._lock:
                self._cancelled.discard(job_id)
            self._queue.put(job_id)
        return ok

    def cancel(self, job_id: str) -> bool:
        if self.store.update_if(job_id, ("queued",), status="cancelled", speed=None, eta=None):
            return True
        job = self.store.get(job_id)
        if job and job["status"] in ACTIVE:
            with self._lock:
                self._cancelled.add(job_id)
            return True
        return False

    def remove(self, job_id: str) -> bool:
        """حذف مهمة منتهية مع ملفاتها. المهام النشطة يجب إلغاؤها أولاً."""
        job = self.store.get(job_id)
        if not job or job["status"] in ACTIVE:
            return False
        self._cleanup(job_id, final=True)
        self.store.delete(job_id)
        return True

    # ---------- العمال ----------
    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._run(job_id)
            except Exception:  # لا نسمح لخطأ غير متوقع بإيقاف العامل
                log.exception("unexpected error in job %s", job_id)
                self.store.update(job_id, status="failed", error="خطأ داخلي غير متوقع")
            finally:
                with self._lock:
                    self._cancelled.discard(job_id)
                self._queue.task_done()

    def _run(self, job_id: str) -> None:
        job = self.store.get(job_id)
        if not job or not self.store.update_if(job_id, ("queued",), status="downloading", error=None):
            return  # أُلغيت أو حُذفت أثناء الانتظار
        s = self.settings
        out_dir, tmp_dir = s.downloads_dir / job_id, s.tmp_dir / job_id

        def is_cancelled() -> bool:
            with self._lock:
                return job_id in self._cancelled

        state = {"t": 0.0, "p": 0.0}

        def on_progress(pct, speed, eta, phase) -> None:
            if is_cancelled():
                raise DownloadCancelled()
            now = time.monotonic()
            if phase == "downloading" and now - state["t"] < 0.5:
                return  # تخفيف الكتابة في قاعدة البيانات
            state["t"] = now
            fields = {"status": "processing" if phase == "processing" else "downloading",
                      "speed": speed, "eta": eta}
            if pct is not None:
                state["p"] = max(state["p"], pct)
                fields["progress"] = round(state["p"], 1)
            self.store.update(job_id, **fields)

        for attempt in range(1, s.max_attempts + 1):
            try:
                self.store.update(job_id, attempts=attempt, status="downloading")
                path: Path = self._download(
                    job["url"], job["option_id"], out_dir, tmp_dir, on_progress, is_cancelled, s
                )
                self.store.update(job_id, status="completed", progress=100, speed=None, eta=0,
                                  filename=path.name, filesize=path.stat().st_size, error=None)
                shutil.rmtree(tmp_dir, ignore_errors=True)  # تنظيف المؤقت بعد النجاح
                return
            except Exception as exc:  # noqa: BLE001
                if is_cancelled() or isinstance(exc, DownloadCancelled):
                    self._cleanup(job_id, final=True)
                    self.store.update(job_id, status="cancelled", speed=None, eta=None)
                    return
                message, permanent = classify(exc)
                log.warning("job %s attempt %s failed: %s", job_id, attempt, exc)
                if permanent or attempt >= s.max_attempts:
                    if permanent:
                        self._cleanup(job_id, final=True)
                    self.store.update(job_id, status="failed", speed=None, eta=None, error=message)
                    return
                self.store.update(job_id, error=f"{message} — إعادة المحاولة ({attempt}/{s.max_attempts})")
                self._sleep(min(s.backoff_base * 2 ** (attempt - 1), 60), is_cancelled)
                if self._stop.is_set():
                    return
                if is_cancelled():
                    self._cleanup(job_id, final=True)
                    self.store.update(job_id, status="cancelled", speed=None, eta=None)
                    return

    def _sleep(self, seconds: float, is_cancelled: Callable[[], bool]) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self._stop.is_set() and not is_cancelled():
            time.sleep(0.1)

    # ---------- التنظيف ----------
    def _cleanup(self, job_id: str, final: bool) -> None:
        shutil.rmtree(self.settings.tmp_dir / job_id, ignore_errors=True)
        if final:
            shutil.rmtree(self.settings.downloads_dir / job_id, ignore_errors=True)

    def _janitor(self) -> None:
        while not self._stop.wait(600):
            try:
                self.cleanup_expired()
            except Exception:
                log.exception("janitor failed")

    def cleanup_expired(self) -> None:
        ttl = self.settings.file_ttl_hours * 3600
        now = time.time()
        for job in self.store.list(limit=10_000):
            if job["status"] == "completed" and now - job["updated_at"] > ttl:
                self._cleanup(job["id"], final=True)
                self.store.update(job["id"], status="expired", filename=None, filesize=None)
            elif job["status"] in ("failed", "cancelled") and now - job["updated_at"] > ttl * 2:
                self._cleanup(job["id"], final=True)
