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
