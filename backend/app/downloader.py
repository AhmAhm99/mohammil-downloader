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
        "paths":
