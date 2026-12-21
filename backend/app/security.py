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
