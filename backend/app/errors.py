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
