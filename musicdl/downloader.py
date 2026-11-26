"""All network access, through yt-dlp as a library.
Search: YouTube, then SoundCloud (videos: YouTube only). A URL is used as given."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from yt_dlp import YoutubeDL

from . import config, matching

SEARCHES = (("ytsearch", "YouTube"), ("scsearch", "SoundCloud"))
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class DownloadError(Exception):
    """A problem worth showing to the user as-is (no match, too long, site error)."""


class Cancelled(Exception):
    pass


def _base_opts() -> dict[str, Any]:
    return {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "socket_timeout": config.SOCKET_TIMEOUT_S, "retries": 3, "logger": _QuietLogger()}


class _QuietLogger:
    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def short_error(exc: BaseException) -> str:
    msg = _ANSI.sub("", str(exc)).replace("ERROR: ", "").strip()
    return (msg.splitlines() or ["Unknown error"])[0][:200]


def _entry_url(entry: dict[str, Any]) -> str | None:
    url = entry.get("webpage_url") or entry.get("url")
    if url and str(url).startswith("http"):
        return str(url)
    if entry.get("ie_key") == "Youtube" and entry.get("id"):
        return f"https://www.youtube.com/watch?v={entry['id']}"
    return None


def resolve(query: str, kind: str = "audio") -> str:
    """Query line -> URL of the best matching page."""
    if matching.is_url(query):
        return query
    with YoutubeDL({**_base_opts(), "skip_download": True, "extract_flat": "in_playlist"}) as ydl:
        # SoundCloud has no video, so video searches stay on YouTube
        for prefix, _site in (SEARCHES if kind == "audio" else SEARCHES[:1]):
            try:
                info = ydl.extract_info(f"{prefix}{config.SEARCH_RESULTS}:{query}", download=False)
            except Exception:  # one site failing must not stop the next one
                continue
            best = matching.pick(list((info or {}).get("entries") or []), query, kind)
            if best and (url := _entry_url(best)):
                return url
    raise DownloadError("No matching result on YouTube or SoundCloud" if kind == "audio"
                        else "No matching video on YouTube")


def _kind_opts(kind: str, workdir: Path, max_height: int | None = None) -> dict[str, Any]:
    # the site's picture is saved next to the file and used as the thumbnail
    out = {"outtmpl": str(workdir / "%(id)s.%(ext)s"), "writethumbnail": True}
    if kind == "video":
        h = max_height or config.VIDEO_MAX_HEIGHT
        # H.264 + AAC first (QuickTime cannot play VP9/AV1), anything else as a fallback
        return {**out, "format": f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/b[height<={h}][vcodec^=avc1]/"
                                 f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/bv*[height<={h}]+ba/b",
                "merge_output_format": "mp4", "max_filesize": config.MAX_VIDEO_DOWNLOAD_BYTES,
                "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
                                   {"key": "FFmpegMetadata"}]}
    return {**out, "format": "bestaudio/best", "max_filesize": config.MAX_DOWNLOAD_BYTES,
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                "preferredquality": config.MP3_QUALITY_KBPS},
                               {"key": "FFmpegMetadata"}]}


def download(url: str, workdir: Path, kind: str = "audio", max_height: int | None = None,
             on_progress: Callable[[float], None] | None = None,
             should_cancel: Callable[[], bool] | None = None) -> tuple[dict[str, Any], Path]:
    """Download one page as mp3 or mp4 (video capped at max_height); returns (info, file)."""
    def hook(d: dict[str, Any]) -> None:
        if should_cancel and should_cancel():
            raise Cancelled()
        if on_progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                on_progress(min(99.0, 100.0 * d.get("downloaded_bytes", 0) / total))

    opts = {**_base_opts(), **_kind_opts(kind, workdir, max_height), "progress_hooks": [hook]}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise DownloadError("Nothing found at this URL")
        if info.get("_type") in ("playlist", "multi_video"):
            raise DownloadError("Playlists are not supported; add the songs one per line")
        duration = info.get("duration")
        if isinstance(duration, (int, float)) and duration > config.MAX_TRACK_SECONDS:
            raise DownloadError(f"Too long ({int(duration) // 60} min); limit is "
                                f"{config.MAX_TRACK_SECONDS // 60} min")
        info = ydl.process_ie_result(info, download=True) or info
    ext = config.EXTENSIONS[kind]
    files = sorted(workdir.glob(f"*{ext}"))
    if not files:
        raise DownloadError(f"Conversion to {ext[1:]} failed (is ffmpeg installed?)")
    return info, files[0]


def fetch_thumbnail(url: str, workdir: Path) -> Path | None:
    """Only the page's picture, no media (for items downloaded before thumbnails existed)."""
    opts = {**_base_opts(), "skip_download": True, "writethumbnail": True,
            "outtmpl": str(workdir / "%(id)s.%(ext)s")}
    with YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    hits = sorted(p for p in workdir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    return hits[0] if hits else None
