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
