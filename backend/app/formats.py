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
