import pytest

from musicdl import config, db, service
from tests.conftest import run_queue


def _rows():
    with db.connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM tracks ORDER BY id")]


def test_same_list_twice_downloads_once(fresh):
    assert service.enqueue("Artist - Song A\nArtist - Song B") == {"added": 2, "requeued": 0, "existing": 0, "invalid": 0}
    run_queue()
    r = service.enqueue("artist – song a\nArtist - Song B")
    assert r == {"added": 0, "requeued": 0, "existing": 2, "invalid": 0}
    run_queue()
    assert len(fresh.calls) == 2
    assert sorted(p.name for p in config.LIBRARY_DIR.iterdir()) == ["Artist - Song A.mp3", "Artist - Song B.mp3"]


def test_same_video_under_another_name_is_marked_duplicate(fresh):
    fresh.ids = {"Song A": "vid1", "Artist - Song A (official)": "vid1"}
    service.enqueue("Song A\nArtist - Song A (official)")
    run_queue()
    rows = _rows()
    assert [r["status"] for r in rows] == ["done", "duplicate"]
    assert rows[1]["dup_of"] == rows[0]["id"]
    assert len(list(config.LIBRARY_DIR.iterdir())) == 1


def test_failed_line_is_retried_when_added_again(fresh):
    fresh.fail = {"Nope - Nothing": "No matching result on YouTube or SoundCloud"}
    service.enqueue("Nope - Nothing")
    run_queue()
    assert _rows()[0]["status"] == "failed"
    assert service.summary()["failed"][0]["error"].startswith("No matching")
    fresh.fail = {}
    assert service.enqueue("Nope - Nothing")["requeued"] == 1
    run_queue()
    assert _rows()[0]["status"] == "done"


def test_retry_with_url_replaces_wrong_match_and_trashes_old_file(fresh):
    service.enqueue("Artist - Song")
    run_queue()
    tid = _rows()[0]["id"]
    service.retry(tid, "https://www.youtube.com/watch?v=right")
    run_queue()
    row = _rows()[0]
    assert row["status"] == "done" and row["source_id"] == "Youtube:right"
    assert (config.TRASH_DIR / "Artist - Song.mp3").exists()
    assert (config.LIBRARY_DIR / "Artist - Song.mp3").exists()


def test_rename_moves_file_and_refuses_clash_and_traversal(fresh):
    service.enqueue("A - One\nA - Two")
    run_queue()
    one, two = _rows()
    assert service.rename(one["id"], "../Better Name.mp3") == "Better Name.mp3"
    assert (config.LIBRARY_DIR / "Better Name.mp3").exists()
    assert not (config.LIBRARY_DIR.parent / "Better Name.mp3").exists()
    with pytest.raises(service.Conflict):
        service.rename(two["id"], "Better Name")
    with pytest.raises(service.Invalid):
        service.rename(two["id"], "///")


def test_case_only_rename_works(fresh):
    service.enqueue("a - one")
    run_queue()
    tid = _rows()[0]["id"]
    assert service.rename(tid, "A - One") == "A - One.mp3"


def test_delete_moves_file_to_trash(fresh):
    service.enqueue("A - One")
    run_queue()
    service.delete(_rows()[0]["id"], move_file_to_trash=True)
    assert _rows() == []
    assert (config.TRASH_DIR / "A - One.mp3").exists()


def test_file_removed_outside_app_shows_missing_and_can_be_requeued(fresh):
    service.enqueue("A - One")
    run_queue()
    (config.LIBRARY_DIR / "A - One.mp3").unlink()
    assert service.list_library()["tracks"][0]["status"] == "missing"
    assert service.enqueue("A - One")["requeued"] == 1
    run_queue()
    assert (config.LIBRARY_DIR / "A - One.mp3").exists()


def test_name_collision_on_disk_gets_suffix(fresh):
    config.LIBRARY_DIR.mkdir(parents=True)
    (config.LIBRARY_DIR / "A - One.mp3").write_bytes(b"user's own file")
    service.enqueue("A - One")
    run_queue()
    assert _rows()[0]["filename"] == "A - One (2).mp3"
    assert (config.LIBRARY_DIR / "A - One.mp3").read_bytes() == b"user's own file"


def test_library_reports_busy_while_a_row_is_downloading(fresh, monkeypatch):
    # regression: "busy" used to be read separately and could be False next to a "downloading" row
    service.enqueue("A - One")
    with db.connect() as c:
        c.execute("UPDATE tracks SET status='downloading'")
    monkeypatch.setattr(service.worker, "busy", lambda: False)  # the moment the download finishes
    lib = service.list_library()
    assert lib["tracks"][0]["status"] == "downloading" and lib["busy"] is True


def test_file_manager_uses_xdg_open_off_macos_and_refuses_without_it(fresh, monkeypatch):
    calls = []
    monkeypatch.setattr(service.sys, "platform", "linux")
    monkeypatch.setattr(service.subprocess, "run", lambda argv, **kw: calls.append(argv))
    monkeypatch.setattr(service.shutil, "which", lambda name: "/usr/bin/xdg-open")
    service.open_folder(None)
    assert calls == [["xdg-open", str(config.LIBRARY_DIR.resolve())]]
    monkeypatch.setattr(service.shutil, "which", lambda name: None)
    with pytest.raises(service.Invalid):
        service.open_folder(None)
