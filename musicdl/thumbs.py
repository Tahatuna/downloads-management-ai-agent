"""Thumbnails: one small jpg per track, made with ffmpeg (fixed argv, no shell).

Source: the site's picture, else a frame of the video.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import applog, config

log = applog.get("thumbs")

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")


def path_for(track_id: int) -> Path:
    return config.THUMB_DIR / f"{int(track_id)}.jpg"


def find_image(workdir: Path) -> Path | None:
    hits = sorted(p for p in workdir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    return hits[0] if hits else None


def _ffmpeg(args: list[str], dst: Path) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.jpg")
    cmd = ["ffmpeg", "-y", "-v", "error", *args, "-frames:v", "1", "-vf", f"scale={config.THUMB_WIDTH}:-2",
           "-q:v", "4", str(tmp)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=config.FFMPEG_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("thumbnail failed", extra={"ctx": {"error": str(e)[:200]}})
        tmp.unlink(missing_ok=True)
        return False
    tmp.replace(dst)
    return True


def from_image(src: Path, dst: Path) -> bool:
    return _ffmpeg(["-i", str(src)], dst)


def from_video(src: Path, dst: Path, duration: int | None) -> bool:
    seek = f"{(duration or 0) * config.THUMB_SEEK_FRACTION:.1f}"
    return _ffmpeg(["-ss", seek, "-i", str(src)], dst)
