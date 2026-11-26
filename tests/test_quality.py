import plistlib
import subprocess
import sys

import pytest

from musicdl import config, db, downloader, service
from tests.conftest import run_queue


def _only_track():
    with db.connect() as c:
        return dict(c.execute("SELECT * FROM tracks").fetchone())


def test_video_quality_is_passed_to_downloader_and_stored(fresh):
    service.enqueue("https://www.youtube.com/watch?v=abc", "video", max_height=360)
    run_queue()
    t = _only_track()
    assert fresh.heights == [360]
    assert (t["max_height"], t["height"], t["status"]) == (360, 360, "done")


@pytest.mark.parametrize("kind,height", [("audio", 360), ("video", 999)])
def test_quality_is_refused_for_audio_or_unknown_heights(fresh, kind, height):
    with pytest.raises(service.Invalid):
        service.enqueue("A - B", kind, max_height=height)


def test_format_string_caps_height(tmp_path):
    fmt = downloader._kind_opts("video", tmp_path, 360)["format"]
    assert "[height<=360]" in fmt and "1080" not in fmt


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder metadata is macOS only")
def test_source_link_is_recorded_for_finder_get_info(fresh):
    url = "https://www.youtube.com/watch?v=abc"
    service.enqueue(url, "video", max_height=360)
    run_queue()
    path = config.LIBRARY_DIR / _only_track()["filename"]
    raw = subprocess.run(["xattr", "-px", service.WHERE_FROMS_ATTR, str(path)], capture_output=True, text=True,
                         check=True).stdout
    assert plistlib.loads(bytes.fromhex("".join(raw.split()))) == [url]
    # moving into a folder keeps it (a rename on the same disk)
    f = service.create_folder("sport")
    service.move_track(_only_track()["id"], f["id"])
    moved = config.LIBRARY_DIR / "sport" / path.name
    assert subprocess.run(["xattr", "-p", service.WHERE_FROMS_ATTR, str(moved)], capture_output=True).returncode == 0
