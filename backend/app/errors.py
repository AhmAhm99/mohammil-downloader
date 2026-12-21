mkdir -p mohammil/backend/app mohammil/backend/tests mohammil/web mohammil/.github/workflows
cd mohammil
touch backend/app/__init__.py

cat > backend/app/errors.py <<'EOF'
"""أخطاء مشتركة وتحويل رسائل الأخطاء إلى رسائل واضحة للمستخدم."""
from __future__ import annotations

import re

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class DownloadCancelled(Exception):
    """يُرفع عندما يلغي المستخدم التحميل."""


# (كلمات مفتاحية بحروف صغيرة, الرسالة للمستخدم, خطأ دائم؟)
# الترتيب مهم: أول قاعدة تتطابق هي التي تُستخدم.
_RULES: tuple[tuple[tuple[str, ...], str, bool], ...] = (
    (("unsupported url",), "الرابط غير مدعوم", True),
    (("no space left", "disk quota"), "مساحة التخزين ممتلئة", True),
    (("drm",), "المحتوى محمي (DRM) ولا يمكن تحميله", True),
    (("requested format", "format is not available"), "الجودة المطلوبة غير متوفرة لهذا المصدر", True),
    (
        ("private video", "sign in", "log in", "login required", "members-only", "members only"),
        "المحتوى خاص أو يتطلب تسجيل الدخول",
        True,
    ),
    (
        ("unavailable", "has been removed", "removed by", "not available", "does not exist"),
        "المحتوى غير متاح أو تم حذفه (قد ينتهي الرابط)",
        True,
    ),
    (("ffmpeg", "postprocessing"), "فشلت معالجة الوسائط (FFmpeg)", False),
    (
        ("timed out", "timeout", "connection", "network", "temporar", "reset by peer",
         "502", "503", "504", "429"),
        "انقطع الاتصال بالشبكة",
        False,
    ),
)


def classify(exc: BaseException) -> tuple[str, bool]:
    """يعيد (رسالة واضحة, هل الخطأ دائم فلا فائدة من إعادة المحاولة)."""
    raw = _ANSI.sub("", str(exc)).strip()
    low = raw.lower()
    for markers, message, permanent in _RULES:
        if any(m in low for m in markers):
            return message, permanent
    return "فشل التحميل: " + raw[:200], False
EOF

cat > backend/app/config.py <<'EOF'
"""الإعدادات: تُقرأ كلها من متغيرات البيئة."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, "1" if default else "0").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    max_concurrent: int = 2        # عدد التحميلات المتوازية
    max_attempts: int = 4          # محاولات المهمة عند خطأ مؤقت
    backoff_base: float = 2.0      # تراجع أسي: 2، 4، 8، ... ثانية
    socket_timeout: int = 20       # مهلة الاتصال بالثواني
    fragment_threads: int = 4      # أجزاء متوازية داخل الملف الواحد
    file_ttl_hours: int = 24       # مدة الاحتفاظ بالملفات المكتملة
    api_key: str = ""              # اتركه فارغاً لتعطيل المصادقة
    use_aria2: bool = False        # اتصالات متعددة عبر aria2c إن وُجد
    allow_private_urls: bool = False
    prefer_codec: str = "h264"     # h264 | hevc | any
    cookies_file: str = ""         # ملف كوكيز اختياري لحسابك أنت (Netscape format)

    @property
    def downloads_dir(self) -> Path:
        return self.data_dir / "downloads"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobs.db"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.downloads_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    return Settings(
        data_dir=Path(os.getenv("DATA_DIR", "./data")).resolve(),
        max_concurrent=max(1, _int("MAX_CONCURRENT", 2)),
        max_attempts=max(1, _int("MAX_ATTEMPTS", 4)),
        socket_timeout=max(5, _int("SOCKET_TIMEOUT", 20)),
        fragment_threads=max(1, min(16, _int("FRAGMENT_THREADS", 4))),
        file_ttl_hours=max(1, _int("FILE_TTL_HOURS", 24)),
        api_key=os.getenv("API_KEY", ""),
        use_aria2=_flag("USE_ARIA2", False),
        allow_private_urls=_flag("ALLOW_PRIVATE_URLS", False),
        prefer_codec=os.getenv("PREFER_CODEC", "h264").lower(),
        cookies_file=os.getenv("COOKIES_FILE", ""),
    )
EOF

cat > backend/app/security.py <<'EOF'
"""التحقق من الروابط: يمنع الروابط غير الصالحة وهجمات SSRF نحو الشبكة الداخلية."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class InvalidURL(ValueError):
    """رابط غير صالح أو غير مسموح."""


def validate_url(url: str, allow_private: bool = False) -> str:
    url = (url or "").strip()
    if not url or len(url) > 2048:
        raise InvalidURL("الرابط فارغ أو طويل جداً")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidURL("يُسمح فقط بروابط http و https")
    if not parsed.hostname:
        raise InvalidURL("الرابط غير صالح")
    if parsed.username or parsed.password:
        raise InvalidURL("الروابط التي تحتوي على اسم مستخدم أو كلمة مرور غير مسموحة")
    if allow_private:
        return url
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise InvalidURL("تعذر العثور على الخادم صاحب الرابط") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise InvalidURL("الروابط الموجهة إلى الشبكة الداخلية غير مسموحة")
    return url
EOF

cat > backend/app/formats.py <<'EOF'
"""بناء قائمة الجودات/الصيغ من بيانات الفيديو، وتحويل الخيار المختار إلى إعدادات yt-dlp."""
from __future__ import annotations

import re
from typing import Any

VIDEO_TARGETS = (2160, 1440, 1080, 720, 480, 360)
VIDEO_NAMES = {2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD"}
AUDIO_OPTIONS = (
    ("a_mp3_320", "MP3 — 320kbps", 320),
    ("a_mp3_256", "MP3 — 256kbps", 256),
    ("a_mp3_128", "MP3 — 128kbps", 128),
    ("a_m4a", "M4A (AAC) — أفضل جودة", 256),
)

_VIDEO_ID = re.compile(r"^v(\d{3,4})$")
_AUDIO_ID = re.compile(r"^a_(?:mp3_(128|256|320)|m4a)$")


def parse_option(option_id: str) -> dict[str, Any]:
    """يتحقق من معرّف الخيار ويعيد وصفاً له. يرفع ValueError إن كان غير صالح."""
    if m := _VIDEO_ID.match(option_id or ""):
        height = int(m.group(1))
        if not 144 <= height <= 4320:
            raise ValueError("جودة غير صالحة")
        return {"kind": "video", "height": height}
    if m := _AUDIO_ID.match(option_id or ""):
        if m.group(1):
            return {"kind": "audio", "codec": "mp3", "quality": m.group(1)}
        return {"kind": "audio", "codec": "m4a", "quality": "0"}
    raise ValueError("خيار الجودة غير صالح")


def _codec_filter(prefer: str) -> str:
    if prefer == "hevc":
        return "[vcodec~='^(hev1|hvc1)']"
    if prefer == "h264":
        return "[vcodec^=avc1]"
    return ""


def ydl_options(option_id: str, prefer_codec: str = "h264") -> dict[str, Any]:
    """إعدادات yt-dlp الخاصة بالخيار: المحدد، صيغة الدمج، ومعالجات ما بعد التحميل."""
    opt = parse_option(option_id)
    if opt["kind"] == "video":
        h = opt["height"]
        cf = _codec_filter(prefer_codec)
        selector = (
            f"bv[height<={h}]{cf}+ba[ext=m4a]/"
            f"bv[height<={h}]+ba/"
            f"b[height<={h}]/b"
        )
        return {"format": selector, "merge_output_format": "mp4/mkv", "postprocessors": [
            {"key": "FFmpegMetadata"},
        ]}
    audio_format = "bestaudio/best" if opt["codec"] == "mp3" else "bestaudio[ext=m4a]/bestaudio/best"
    return {"format": audio_format, "postprocessors": [
        {"key": "FFmpegExtractAudio", "preferredcodec": opt["codec"],
         "preferredquality": opt["quality"]},
        {"key": "FFmpegMetadata"},
    ]}


def _size(fmt: dict, duration: float | None) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return int(size)
    tbr = fmt.get("tbr")
    if tbr and duration:
        return int(tbr * 1000 / 8 * duration)
    return None


def build_options(info: dict[str, Any]) -> list[dict[str, Any]]:
    """قائمة الخيارات المتاحة مع الحجم التقديري لكل خيار."""
    duration = info.get("duration")
    formats = info.get("formats") or []
    videos = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    audios = [f for f in formats
              if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
    best_audio = max((s for f in audios if (s := _size(f, duration))), default=0)

    options: list[dict[str, Any]] = []
    if videos:
        heights = sorted({f["height"] for f in videos})
        top = heights[-1]
        wanted = sorted({t for t in VIDEO_TARGETS if t <= top} | {top}, reverse=True)
        for h in wanted:
            # أقرب جودة متوفرة لا تتجاوز h
            actual = max(x for x in heights if x <= h) if any(x <= h for x in heights) else None
            if actual is None:
                continue
            sizes = [s for f in videos if f["height"] == actual and (s := _size(f, duration))]
            est = (max(sizes) + best_audio) if sizes else None
            name = VIDEO_NAMES.get(h)
            options.append({
                "id": f"v{h}", "kind": "video", "container": "MP4",
                "label": f"{h}p" + (f" — {name}" if name else ""),
                "estimated_size": est,
            })
    for oid, label, kbps in AUDIO_OPTIONS:
        est = int(duration * kbps * 1000 / 8) if duration else None
        options.append({"id": oid, "kind": "audio", "container": label.split(" ")[0],
                        "label": label, "estimated_size": est})
    return options
EOF

cat > backend/app/extractor.py <<'EOF'
"""تحليل الرابط: جلب العنوان والمدة والصورة المصغرة والجودات المتاحة (بدون تحميل)."""
from __future__ import annotations

from typing import Any

from .config import Settings
from .formats import build_options


def analyze(url: str, settings: Settings) -> dict[str, Any]:
    import yt_dlp  # استيراد متأخر ليبقى بقية النظام قابلاً للاختبار بدونه

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": settings.socket_timeout,
        "extractor_retries": 2,
    }
    if settings.cookies_file:
        opts["cookiefile"] = settings.cookies_file
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ValueError("تعذر قراءة بيانات الرابط")
    if info.get("_type") == "playlist":
        raise ValueError("روابط القوائم غير مدعومة، استخدم رابط فيديو واحد")
    return {
        "url": url,
        "title": info.get("title") or "بدون عنوان",
        "uploader": info.get("uploader"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "options": build_options(info),
    }
EOFcat > backend/app/downloader.py <<'EOF'
"""محرك التحميل: يغلّف yt-dlp ويستخدم FFmpeg لدمج الصوت والفيديو أو تحويل الصيغ."""
from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import DownloadCancelled
from .formats import ydl_options

# on_progress(percent|None, speed|None, eta|None, phase)  ← phase: downloading | processing
ProgressFn = Callable[[float | None, float | None, int | None, str], None]


def download(
    url: str,
    option_id: str,
    out_dir: Path,
    tmp_dir: Path,
    on_progress: ProgressFn,
    is_cancelled: Callable[[], bool],
    settings: Settings,
) -> Path:
    import yt_dlp

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    seen: list[str] = []

    def progress_hook(d: dict[str, Any]) -> None:
        if is_cancelled():
            raise DownloadCancelled()
        if d.get("status") != "downloading":
            return
        name = d.get("filename") or d.get("tmpfilename") or ""
        if name not in seen:
            seen.append(name)
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        part = min((d.get("downloaded_bytes") or 0) / total, 1.0) if total else 0.0
        streams = len((d.get("info_dict") or {}).get("requested_formats") or [1])
        overall = (len(seen) - 1 + part) / max(streams, len(seen)) * 100
        on_progress(min(overall, 99.0), d.get("speed"), d.get("eta"), "downloading")

    def pp_hook(d: dict[str, Any]) -> None:
        if is_cancelled():
            raise DownloadCancelled()
        if d.get("status") == "started":
            on_progress(99.0, None, None, "processing")

    opts: dict[str, Any] = {
        "outtmpl": "%(title).80s [%(id)s].%(ext)s",
        "paths": {"home": str(out_dir), "temp": str(tmp_dir)},
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "windowsfilenames": True,
        # الثبات والاستئناف: ملفات .part تبقى في tmp ويُكمل منها عند إعادة المحاولة
        "continuedl": True,
        "retries": 5,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "file_access_retries": 3,
        "socket_timeout": settings.socket_timeout,
        "retry_sleep_functions": {  # تراجع أسي
            "http": lambda n: min(2 ** n, 30),
            "fragment": lambda n: min(2 ** n, 30),
            "extractor": lambda n: min(2 ** n, 30),
        },
        # السرعة: تحميل أجزاء الملف بالتوازي (DASH/HLS)
        "concurrent_fragment_downloads": settings.fragment_threads,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
        **ydl_options(option_id, settings.prefer_codec),
    }
    if settings.cookies_file:
        opts["cookiefile"] = settings.cookies_file
    if settings.use_aria2 and shutil.which("aria2c"):
        opts["external_downloader"] = {"default": "aria2c"}
        opts["external_downloader_args"] = {
            "aria2c": ["-x", "8", "-s", "8", "-k", "1M", "--summary-interval=0"]
        }

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)

    for item in (info or {}).get("requested_downloads") or []:
        path = Path(item.get("filepath") or "")
        if path.is_file():
            return path
    files = [p for p in out_dir.iterdir() if p.is_file() and p.suffix != ".part"]
    if not files:
        raise RuntimeError("لم يتم إنتاج أي ملف")
    return max(files, key=lambda p: p.stat().st_size)
EOF

cat > backend/app/store.py <<'EOF'
"""تخزين المهام في SQLite لتبقى حالتها بعد إعادة تشغيل الخادم."""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ACTIVE = ("queued", "downloading", "processing")
_FIELDS = {"title", "thumbnail", "status", "progress", "speed", "eta",
           "filename", "filesize", "error", "attempts"}


class Store:
    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, url TEXT NOT NULL, option_id TEXT NOT NULL,
                    title TEXT, thumbnail TEXT, status TEXT NOT NULL,
                    progress REAL DEFAULT 0, speed REAL, eta INTEGER,
                    filename TEXT, filesize INTEGER, error TEXT,
                    attempts INTEGER DEFAULT 0, created_at REAL, updated_at REAL)"""
            )
            self._conn.commit()

    def create(self, url: str, option_id: str, title: str | None, thumbnail: str | None) -> dict:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs(id,url,option_id,title,thumbnail,status,created_at,updated_at)"
                " VALUES(?,?,?,?,?,'queued',?,?)",
                (job_id, url, option_id, title, thumbnail, now, now),
            )
            self._conn.commit()
        return self.get(job_id)  # type: ignore[return-value]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(statuses))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs WHERE status IN ({marks})", statuses
            ).fetchall()
        return [dict(r) for r in rows]

    def update(self, job_id: str, **fields: Any) -> None:
        self.update_if(job_id, None, **fields)

    def update_if(self, job_id: str, from_statuses: tuple[str, ...] | None, **fields: Any) -> bool:
        """تحديث مشروط بالحالة الحالية؛ يعيد True إن تم التحديث (يمنع تعارض السباقات)."""
        bad = set(fields) - _FIELDS
        if bad:
            raise ValueError(f"حقول غير مسموحة: {bad}")
        sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        params: list[Any] = [*fields.values(), time.time(), job_id]
        sql = f"UPDATE jobs SET {sets} WHERE id=?"
        if from_statuses:
            sql += " AND status IN (%s)" % ",".join("?" * len(from_statuses))
            params += list(from_statuses)
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.rowcount > 0

    def delete(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            self._conn.commit()
EOF

cat > backend/app/manager.py <<'EOF'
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
EOF

cat > backend/app/main.py <<'EOF'
"""واجهة REST (FastAPI) + تقديم واجهة الويب."""
from __future__ import annotations

import hmac
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import extractor
from .config import load_settings
from .errors import classify
from .formats import parse_option
from .manager import DownloadManager
from .security import InvalidURL, validate_url
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

settings = load_settings()
settings.ensure_dirs()
store = Store(settings.db_path)
manager = DownloadManager(store, settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    manager.start()
    yield
    manager.stop()


app = FastAPI(title="Media Downloader", version="1.0.0", lifespan=lifespan)


def require_key(request: Request) -> None:
    if not settings.api_key:
        return
    supplied = request.headers.get("x-api-key") or request.query_params.get("key") or ""
    if not hmac.compare_digest(supplied, settings.api_key):
        raise HTTPException(401, "مفتاح API غير صحيح")


api = APIRouter(prefix="/api", dependencies=[Depends(require_key)])


class AnalyzeIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class DownloadIn(AnalyzeIn):
    option_id: str = Field(max_length=32)
    title: str | None = Field(default=None, max_length=300)
    thumbnail: str | None = Field(default=None, max_length=2048)


def _checked_url(url: str) -> str:
    try:
        return validate_url(url, settings.allow_private_urls)
    except InvalidURL as exc:
        raise HTTPException(400, str(exc)) from exc


def _public(job: dict) -> dict:
    out = dict(job)
    out["file_url"] = f"/api/downloads/{job['id']}/file" if job["status"] == "completed" else None
    return out


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@api.post("/analyze")
def analyze(body: AnalyzeIn) -> dict:
    url = _checked_url(body.url)
    try:
        return extractor.analyze(url, settings)
    except ValueError as exc:  # رسائل عربية جاهزة من المحلل
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, classify(exc)[0]) from exc


@api.post("/downloads", status_code=201)
def create_download(body: DownloadIn) -> dict:
    url = _checked_url(body.url)
    try:
        parse_option(body.option_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    thumb = body.thumbnail if body.thumbnail and body.thumbnail.startswith(("http://", "https://")) else None
    return _public(manager.submit(url, body.option_id, body.title, thumb))


@api.get("/downloads")
def list_downloads() -> list[dict]:
    return [_public(j) for j in store.list(100)]


def _job_or_404(job_id: str) -> dict:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "المهمة غير موجودة")
    return job


@api.get("/downloads/{job_id}")
def get_download(job_id: str) -> dict:
    return _public(_job_or_404(job_id))


@api.post("/downloads/{job_id}/retry")
def retry_download(job_id: str) -> dict:
    _job_or_404(job_id)
    if not manager.retry(job_id):
        raise HTTPException(409, "لا يمكن إعادة المحاولة في الحالة الحالية")
    return _public(_job_or_404(job_id))


@api.post("/downloads/{job_id}/cancel")
def cancel_download(job_id: str) -> dict:
    _job_or_404(job_id)
    if not manager.cancel(job_id):
        raise HTTPException(409, "المهمة ليست نشطة")
    return _public(_job_or_404(job_id))


@api.delete("/downloads/{job_id}", status_code=204)
def delete_download(job_id: str) -> None:
    _job_or_404(job_id)
    if not manager.remove(job_id):
        raise HTTPException(409, "ألغِ المهمة النشطة أولاً")


@api.get("/downloads/{job_id}/file")
def get_file(job_id: str) -> FileResponse:
    job = _job_or_404(job_id)
    if job["status"] != "completed" or not job["filename"]:
        raise HTTPException(409, "الملف غير جاهز")
    base = (settings.downloads_dir / job_id).resolve()
    path = (base / job["filename"]).resolve()
    if base not in path.parents or not path.is_file():
        raise HTTPException(404, "الملف غير موجود (ربما انتهت صلاحيته)")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, filename=path.name)  # يدعم Range للاستئناف


app.include_router(api)

_web = Path(__file__).resolve().parents[2] / "web"
if _web.is_dir():
    app.mount("/", StaticFiles(directory=_web, html=True), name="web")
EOF

cat > backend/requirements.txt <<'EOF'
fastapi>=0.115
uvicorn[standard]>=0.30
yt-dlp>=2025.1.1
pydantic>=2.6
EOF

cat > backend/requirements-dev.txt <<'EOF'
pytest>=8
ruff>=0.6
EOF

cat > backend/pyproject.toml <<'EOF'
[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]

[tool.ruff]
line-length = 110
target-version = "py310"

[tool.ruff.lint]
select = ["E", "F", "I"]
EOFcat > web/manifest.json <<'EOF'
{
  "name": "محمّل الوسائط",
  "short_name": "محمّل",
  "start_url": "/",
  "display": "standalone",
  "dir": "rtl",
  "lang": "ar",
  "background_color": "#0f172a",
  "theme_color": "#0f172a"
}
EOF

cat > web/index.html <<'EOF'
<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0f172a">
<link rel="manifest" href="manifest.json">
<title>محمّل الوسائط</title>
<style>
  :root { --bg:#0f172a; --card:#1e293b; --line:#334155; --txt:#e2e8f0; --mut:#94a3b8; --acc:#38bdf8; --ok:#4ade80; --err:#f87171; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--txt); font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif; line-height:1.5; }
  main { max-width:720px; margin:0 auto; padding:16px; }
  h1 { font-size:1.4rem; margin:8px 0 16px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:14px; margin-bottom:14px; }
  .row { display:flex; gap:8px; }
  input[type=url] { flex:1; min-width:0; padding:12px; border-radius:10px; border:1px solid var(--line); background:var(--bg); color:var(--txt); font-size:1rem; direction:ltr; text-align:left; }
  button { padding:10px 14px; border:0; border-radius:10px; background:var(--acc); color:#04263a; font-weight:700; font-size:.95rem; cursor:pointer; }
  button.sec { background:transparent; color:var(--txt); border:1px solid var(--line); }
  button:disabled { opacity:.5; cursor:default; }
  .preview { display:flex; gap:12px; margin-bottom:12px; }
  .preview img { width:120px; height:68px; object-fit:cover; border-radius:8px; background:var(--bg); }
  .preview b { display:block; word-break:break-word; }
  .mut { color:var(--mut); font-size:.85rem; }
  .opts { display:grid; grid-template-columns:repeat(auto-fill,minmax(150px,1fr)); gap:8px; }
  .opt { text-align:right; background:var(--bg); color:var(--txt); border:1px solid var(--line); font-weight:500; }
  .opt small { display:block; color:var(--mut); font-weight:400; }
  .job { display:flex; flex-direction:column; gap:6px; }
  .job .top { display:flex; justify-content:space-between; gap:8px; align-items:flex-start; }
  .job .name { word-break:break-word; font-weight:600; }
  .bar { height:8px; border-radius:6px; background:var(--bg); overflow:hidden; }
  .bar i { display:block; height:100%; background:var(--acc); transition:width .4s; }
  .st-completed .bar i { background:var(--ok); } .st-failed .bar i { background:var(--err); }
  .acts { display:flex; gap:8px; flex-wrap:wrap; }
  .acts a, .acts button { padding:6px 12px; font-size:.85rem; }
  a.btn { background:var(--ok); color:#052e16; border-radius:10px; text-decoration:none; font-weight:700; }
  .err { color:var(--err); font-size:.85rem; }
  #msg { color:var(--err); min-height:1.2em; margin-top:8px; font-size:.9rem; }
  footer { color:var(--mut); font-size:.75rem; text-align:center; margin:20px 0; }
</style>
</head>
<body>
<main>
  <h1>⬇️ محمّل الوسائط</h1>

  <section class="card">
    <div class="row">
      <input id="url" type="url" placeholder="الصق الرابط هنا" autocomplete="off">
      <button id="paste" class="sec" title="لصق من الحافظة">لصق</button>
      <button id="go">تحليل</button>
    </div>
    <div id="msg"></div>
  </section>

  <section id="preview" class="card" hidden>
    <div class="preview">
      <img id="thumb" alt="">
      <div><b id="title"></b><span class="mut" id="meta"></span></div>
    </div>
    <div class="opts" id="opts"></div>
  </section>

  <h2 style="font-size:1.1rem">التحميلات</h2>
  <div id="jobs"></div>
  <footer>حمّل فقط المحتوى الذي تملكه أو لديك إذن بتحميله، والتزم بشروط استخدام المنصات.</footer>
</main>

<script>
const $ = s => document.querySelector(s);
let KEY = localStorage.getItem('apiKey') || '';
let current = null;

async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (KEY) headers['X-API-Key'] = KEY;
  const r = await fetch('/api' + path, { ...opts, headers });
  if (r.status === 401) {
    const k = prompt('أدخل مفتاح API');
    if (k) { KEY = k; localStorage.setItem('apiKey', k); return api(path, opts); }
    throw new Error('غير مصرّح');
  }
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'بيانات غير صالحة');
  return data;
}

const fmtBytes = n => {
  if (!n) return '—';
  const u = ['B', 'KB', 'MB', 'GB']; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toFixed(i ? 1 : 0) + ' ' + u[i];
};
const fmtTime = s => {
  if (s == null) return '';
  const m = Math.floor(s / 60), h = Math.floor(m / 60);
  const p = x => String(x).padStart(2, '0');
  return h ? `${h}:${p(m % 60)}:${p(Math.floor(s % 60))}` : `${m}:${p(Math.floor(s % 60))}`;
};
const STATUS = { queued:'قيد الانتظار', downloading:'جاري التحميل', processing:'جاري المعالجة',
  completed:'مكتمل', failed:'فشل', cancelled:'أُلغي', expired:'انتهت الصلاحية' };

function showMsg(t) { $('#msg').textContent = t || ''; }
function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  kids.forEach(k => e.append(k));
  return e;
}

$('#paste').onclick = async () => {
  try { $('#url').value = (await navigator.clipboard.readText()).trim(); $('#go').click(); }
  catch { showMsg('تعذّر الوصول للحافظة، الصق الرابط يدوياً'); }
};
$('#url').addEventListener('keydown', e => { if (e.key === 'Enter') $('#go').click(); });

$('#go').onclick = async () => {
  const url = $('#url').value.trim();
  if (!url) return;
  showMsg(''); $('#preview').hidden = true; $('#go').disabled = true; $('#go').textContent = '...';
  try {
    current = await api('/analyze', { method: 'POST', body: JSON.stringify({ url }) });
    $('#title').textContent = current.title;
    $('#meta').textContent = [current.uploader, fmtTime(current.duration)].filter(Boolean).join(' • ');
    $('#thumb').src = current.thumbnail || '';
    const box = $('#opts'); box.replaceChildren();
    current.options.forEach(o => {
      const b = el('button', { className: 'opt' }, o.label, el('small', {}, `${o.container} • ≈ ${fmtBytes(o.estimated_size)}`));
      b.onclick = () => start(o.id);
      box.append(b);
    });
    $('#preview').hidden = false;
  } catch (e) { showMsg(e.message); }
  $('#go').disabled = false; $('#go').textContent = 'تحليل';
};

async function start(optionId) {
  try {
    await api('/downloads', { method: 'POST', body: JSON.stringify({
      url: current.url, option_id: optionId, title: current.title, thumbnail: current.thumbnail }) });
    $('#preview').hidden = true; $('#url').value = '';
    refresh();
  } catch (e) { showMsg(e.message); }
}

async function act(id, action) {
  try {
    if (action === 'delete') await api('/downloads/' + id, { method: 'DELETE' });
    else await api(`/downloads/${id}/${action}`, { method: 'POST' });
  } catch (e) { showMsg(e.message); }
  refresh();
}

function render(jobs) {
  const box = $('#jobs'); box.replaceChildren();
  if (!jobs.length) box.append(el('p', { className: 'mut' }, 'لا توجد تحميلات بعد.'));
  jobs.forEach(j => {
    const active = ['queued', 'downloading', 'processing'].includes(j.status);
    const info = [STATUS[j.status] || j.status];
    if (j.status === 'downloading') {
      info.push(Math.round(j.progress) + '%');
      if (j.speed) info.push(fmtBytes(j.speed) + '/ث');
      if (j.eta) info.push('متبقي ' + fmtTime(j.eta));
    }
    if (j.status === 'completed') info.push(fmtBytes(j.filesize));
    const acts = el('div', { className: 'acts' });
    if (j.file_url) acts.append(el('a', { className: 'btn', href: j.file_url + (KEY ? '?key=' + encodeURIComponent(KEY) : ''), download: '' }, 'حفظ الملف'));
    if (active) acts.append(el('button', { className: 'sec', onclick: () => act(j.id, 'cancel') }, 'إلغاء'));
    if (['failed', 'cancelled', 'expired'].includes(j.status)) acts.append(el('button', { onclick: () => act(j.id, 'retry') }, 'إعادة المحاولة'));
    if (!active) acts.append(el('button', { className: 'sec', onclick: () => act(j.id, 'delete') }, 'حذف'));
    const card = el('div', { className: `card job st-${j.status}` },
      el('div', { className: 'top' }, el('span', { className: 'name' }, j.title || j.url), el('span', { className: 'mut' }, j.option_id)),
      el('div', { className: 'bar' }, el('i', { style: `width:${j.progress || 0}%` })),
      el('div', { className: 'mut' }, info.join(' • ')));
    if (j.error && j.status !== 'completed') card.append(el('div', { className: 'err' }, j.error));
    card.append(acts);
    box.append(card);
  });
}

let timer;
async function refresh() {
  clearTimeout(timer);
  let delay = 4000;
  try {
    const jobs = await api('/downloads');
    render(jobs);
    if (jobs.some(j => ['queued', 'downloading', 'processing'].includes(j.status))) delay = 1000;
  } catch (e) { showMsg(e.message); }
  timer = setTimeout(refresh, delay);
}
refresh();
</script>
</body>
</html>
EOFcat > Dockerfile <<'EOF'
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg aria2 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend backend
COPY web web

ENV DATA_DIR=/data USE_ARIA2=1 PYTHONUNBUFFERED=1
RUN useradd -m app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
EOF

cat > docker-compose.yml <<'EOF'
services:
  downloader:
    build: .
    ports:
      - "8000:8000"
    volumes:
      - ./data:/data
    environment:
      MAX_CONCURRENT: "2"
      FRAGMENT_THREADS: "4"
      FILE_TTL_HOURS: "24"
      # API_KEY: "ضع-مفتاحاً-طويلاً-هنا"   # فعّله عند نشر الخدمة على الإنترنت
    restart: unless-stopped
EOF

cat > .gitignore <<'EOF'
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
.venv/
data/
*.db
*.part
cookies.txt
.env
EOF

cat > .github/workflows/ci.yml <<'EOF'
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
          cache-dependency-path: backend/requirements*.txt
      - run: pip install -r backend/requirements.txt -r backend/requirements-dev.txt
      - run: ruff check .
        working-directory: backend
      - run: pytest -q
        working-directory: backend

  docker:
    runs-on: ubuntu-latest
    needs: test
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t media-downloader .
EOF

cat > .github/workflows/publish.yml <<'EOF'
name: Publish image

on:
  push:
    tags: ["v*"]

permissions:
  contents: read
  packages: write

jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
      - id: meta
        uses: docker/metadata-action@v5
        with:
          images: ghcr.io/${{ github.repository }}
      - uses: docker/build-push-action@v6
        with:
          context: .
          push: true
          tags: ${{ steps.meta.outputs.tags }}
EOF

cat > backend/tests/test_core.py <<'EOF'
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
EOF

cat > LICENSE <<'EOF'
MIT License

Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
EOF

cat > README.md <<'EOF'
# ⬇️ محمّل (Mohammil)

تطبيق ويب/خادم لتحميل الفيديو والصوت من الروابط العامة بجودات وصيغ متعددة، مبني على yt-dlp و FFmpeg مع طابور مهام واستئناف وإعادة محاولة.

تنبيه: حمّل فقط المحتوى الذي تملكه أو لديك إذن بتحميله، والتزم بشروط استخدام المنصات.

## التشغيل (Docker)

    docker compose up -d --build
    # افتح http://localhost:8000

## التشغيل بدون Docker (يتطلب Python 3.10+ و FFmpeg)

    cd backend
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt -r requirements-dev.txt
    pytest -q
    uvicorn app.main:app --reload

## متغيرات البيئة

MAX_CONCURRENT (2) · MAX_ATTEMPTS (4) · FRAGMENT_THREADS (4) · SOCKET_TIMEOUT (20) · FILE_TTL_HOURS (24) · PREFER_CODEC (h264|hevc|any) · USE_ARIA2 · API_KEY · COOKIES_FILE · DATA_DIR

## API

POST /api/analyze · POST /api/downloads · GET /api/downloads · POST /api/downloads/{id}/cancel · POST /api/downloads/{id}/retry · DELETE /api/downloads/{id} · GET /api/downloads/{id}/file — وثائق تفاعلية على /docs

## الترخيص

MIT
EOF
