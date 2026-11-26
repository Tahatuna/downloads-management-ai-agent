"""Paths and tunables; paths can be overridden with environment variables."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("MUSICDL_DATA_DIR", ROOT / "data"))
# one library folder for mp3s and videos
LIBRARY_DIR = Path(os.environ.get("MUSICDL_LIBRARY_DIR")
                   or os.environ.get("MUSICDL_MUSIC_DIR")  # older name of the same setting
                   or Path.home() / "Music" / "musicdl")
# videos used to live here; moved into LIBRARY_DIR once at start-up
LEGACY_VIDEO_DIR = Path(os.environ.get("MUSICDL_VIDEO_DIR", Path.home() / "Movies" / "musicdl"))
# deleted files are moved here, never erased
_SYSTEM_TRASH = Path.home() / (".Trash" if sys.platform == "darwin" else ".local/share/Trash/files")
TRASH_DIR = Path(os.environ.get("MUSICDL_TRASH_DIR", _SYSTEM_TRASH))
DB_PATH = DATA_DIR / "library.db"
WORK_DIR = DATA_DIR / "work"
LOG_DIR = DATA_DIR / "logs"
BACKUP_DIR = DATA_DIR / "backups"
THUMB_DIR = DATA_DIR / "thumbs"  # one small jpg per track, made by ffmpeg

# what a track is downloaded as; both kinds share one folder tree
KINDS = ("audio", "video")
EXTENSIONS = {"audio": ".mp3", "video": ".mp4"}
MAX_FOLDER_DEPTH = 8


HOST = "127.0.0.1"
PORT = int(os.environ.get("MUSICDL_PORT", "8766"))

# list input
MAX_LINES_PER_REQUEST = 500
MAX_QUERY_CHARS = 300
MAX_NAME_CHARS = 150
MAX_TAG_CHARS = 40
MAX_TAGS_PER_TRACK = 30
MAX_RATING = 10  # one heart press = one point

# thumbnail width in px; video fallback frame at this share of its length
THUMB_WIDTH = 480
THUMB_SEEK_FRACTION = 0.1
FFMPEG_TIMEOUT_S = 30

# matching: skip hour-long mixes and short clips
SEARCH_RESULTS = 5
MIN_TRACK_SECONDS = 30
MAX_TRACK_SECONDS = 15 * 60

# download
MP3_QUALITY_KBPS = "192"
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
VIDEO_MAX_HEIGHT = 1080
# video heights offered in the UI and CLI (a cap, not an exact size)
VIDEO_HEIGHTS = (360, 480, 720, 1080)
MAX_VIDEO_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
SOCKET_TIMEOUT_S = 20
# be gentle with the source sites
PAUSE_BETWEEN_DOWNLOADS_S = float(os.environ.get("MUSICDL_PAUSE_S", "2"))
