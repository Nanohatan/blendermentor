# SPDX-License-Identifier: GPL-3.0-or-later
"""YouTube video references: IDs, URLs and step segments. Pure Python.

Lessons store only an 11-character video ID and second ranges, never a
URL: the browser builds the embed and watch URLs itself, so a lesson cannot
point the player anywhere else.
"""
import math
import re
from urllib.parse import parse_qs, urlsplit

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
MAX_SECONDS = 86400  # a segment must lie within the first 24 hours
MAX_URL = 2048
WATCH_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
               "youtube-nocookie.com", "www.youtube-nocookie.com"}
PATH_PREFIXES = ("/embed/", "/shorts/", "/live/", "/v/")


def is_video_id(value):
    return isinstance(value, str) and VIDEO_ID.fullmatch(value) is not None


def video_id_from_url(url):
    """The video ID of a YouTube URL; ValueError for anything else."""
    if not isinstance(url, str) or len(url) > MAX_URL or any(c.isspace() for c in url.strip()):
        raise ValueError("YouTubeのURLを指定してください")
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.port:
        raise ValueError("YouTubeのURLを指定してください")
    candidate = None
    if host in ("youtu.be", "www.youtu.be"):
        candidate = parts.path[1:]
    elif host in WATCH_HOSTS:
        if parts.path in ("/watch", "/watch/"):
            values = parse_qs(parts.query).get("v", [])
            candidate = values[0] if len(values) == 1 else None
        else:
            for prefix in PATH_PREFIXES:
                if parts.path.startswith(prefix):
                    candidate = parts.path[len(prefix):].rstrip("/")
    if not is_video_id(candidate):
        raise ValueError("URLから動画IDを読み取れません")
    return candidate


def is_seconds(value):
    if type(value) is int:
        return 0 <= value <= MAX_SECONDS
    return type(value) is float and math.isfinite(value) and 0 <= value <= MAX_SECONDS


def is_segment(value):
    """{"start": s, "end": e} with 0 <= s < e <= MAX_SECONDS."""
    return (isinstance(value, dict) and set(value) == {"start", "end"}
            and is_seconds(value["start"]) and is_seconds(value["end"])
            and value["start"] < value["end"])


def clock(seconds):
    """12.5 -> "0:12", 3725 -> "1:02:05" (whole seconds, rounded down)."""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
