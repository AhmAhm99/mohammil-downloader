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
