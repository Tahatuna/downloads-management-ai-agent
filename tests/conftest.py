"""Tests run on temporary folders and never touch the network."""
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="musicdl-test-"))
os.environ["MUSICDL_DATA_DIR"] = str(_TMP / "data")
os.environ["MUSICDL_LIBRARY_DIR"] = str(_TMP / "library")
os.environ["MUSICDL_VIDEO_DIR"] = str(_TMP / "old-videos")
os.environ["MUSICDL_TRASH_DIR"] = str(_TMP / "trash")
os.environ["MUSICDL_PAUSE_S"] = "0"

import shutil  # noqa: E402

import pytest  # noqa: E402

from musicdl import config, db, downloader, service  # noqa: E402


class FakeSource:
    """Stands in for yt-dlp: every query resolves to a fake video; ids can be forced per query."""

    def __init__(self) -> None:
        self.ids: dict[str, str] = {}
        self.fail: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.heights: list[int | None] = []
        self.picture: Path | None = None   # an image yt-dlp would save next to the download
        self.thumb_fetches: list[str] = []

    def resolve(self, query: str, kind: str = "audio") -> str:
        if query in self.fail:
            raise downloader.DownloadError(self.fail[query])
        if query.startswith("http"):  # like the real resolve: a link is used as is
            return query
        return f"https://www.youtube.com/watch?v={self.ids.get(query, 'id-' + str(abs(hash(query))))}"

    def download(self, url, workdir, kind="audio", max_height=None, on_progress=None, should_cancel=None):
        self.calls.append((url, kind))
        self.heights.append(max_height)
        vid = url.rsplit("=", 1)[-1]
        out = Path(workdir) / f"{vid}{config.EXTENSIONS[kind]}"
        out.write_bytes(b"fake media")
        if self.picture:
            shutil.copy(self.picture, Path(workdir) / f"{vid}.webp")
        return {"id": vid, "extractor_key": "Youtube", "title": f"Video {vid}", "duration": 200,
                "channel": "Some Artist - Topic", "track": "Some Track",
                "height": min(max_height or 1080, 1080) if kind == "video" else None}, out


    def fetch_thumbnail(self, url, workdir):
        self.thumb_fetches.append(url)
        if not self.picture:
            return None
        return Path(shutil.copy(self.picture, Path(workdir) / "pic.jpg"))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for d in (config.DATA_DIR, config.LIBRARY_DIR, config.LEGACY_VIDEO_DIR, config.TRASH_DIR):
        shutil.rmtree(d, ignore_errors=True)
    db.migrate()
    src = FakeSource()
    monkeypatch.setattr(downloader, "resolve", src.resolve)
    monkeypatch.setattr(downloader, "download", src.download)
    monkeypatch.setattr(downloader, "fetch_thumbnail", src.fetch_thumbnail)
    yield src


def run_queue() -> None:
    """Process the queue synchronously (what the worker thread does)."""
    while True:
        with db.connect() as c:
            row = c.execute("SELECT * FROM tracks WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if row is None:
            return
        service.process(dict(row), service.worker)
