"""YouTube URL parsing and validation (public URLs only)."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


class YouTubeURLError(ValueError):
    """Raised when a URL is not a usable public YouTube video URL."""


def parse_youtube_url(raw_url: str) -> str:
    """Return the canonical watch URL for a public YouTube video.

    Accepts youtube.com/watch?v=..., youtu.be/..., /shorts/..., /embed/...
    Rejects playlist-only links, non-YouTube hosts and malformed input.
    """
    raw_url = (raw_url or "").strip()
    if not raw_url:
        raise YouTubeURLError("Please paste a YouTube URL.")

    if not raw_url.startswith(("http://", "https://")):
        raw_url = "https://" + raw_url

    parsed = urlparse(raw_url)
    host = parsed.hostname.lower() if parsed.hostname else ""
    if host not in _YT_HOSTS:
        raise YouTubeURLError(
            "Only public YouTube video URLs are supported "
            "(youtube.com/watch?v=... or youtu.be/...)."
        )

    video_id = ""
    if host in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.lstrip("/").split("/")[0]
    elif parsed.path == "/watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        m = re.match(r"^/(?:shorts|embed|live|v)/([A-Za-z0-9_-]{6,})", parsed.path)
        if m:
            video_id = m.group(1)

    if not re.fullmatch(r"[A-Za-z0-9_-]{6,}", video_id):
        raise YouTubeURLError(
            "Could not find a video id in that URL. "
            "Playlist-only links are not supported."
        )

    return f"https://www.youtube.com/watch?v={video_id}"


def video_id_from_url(raw_url: str) -> str:
    parsed = urlparse(parse_youtube_url(raw_url))
    return parse_qs(parsed.query)["v"][0]


def youtube_timestamp_url(video_url: str, start_seconds: float) -> str:
    """A preview link. This is a watch link starting at a timestamp - NOT a
    downloadable MP4 file."""
    v = video_id_from_url(video_url)
    t = max(0, int(round(start_seconds)))
    return f"https://www.youtube.com/watch?v={v}&t={t}s"