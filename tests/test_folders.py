import sqlite3

import pytest

from musicdl import config, db, service
from tests.conftest import run_queue


def _track(tid):
    with db.connect() as c:
        return dict(c.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone())


def _ids():
    with db.connect() as c:
        return [r[0] for r in c.execute("SELECT id FROM tracks ORDER BY id")]


def test_mp3_and_video_share_one_library_and_folder(fresh):
    sport = service.create_folder("sport")
    service.enqueue("Artist - Song", "audio", sport["id"])
    service.enqueue("Artist - Song", "video", sport["id"])
    run_queue()
    assert (config.LIBRARY_DIR / "sport" / "Artist - Song.mp3").exists()
    assert (config.LIBRARY_DIR / "sport" / "Artist - Song.mp4").exists()
    assert [k for _, k in fresh.calls] == ["audio", "video"]
    lib = service.list_library()
    assert sorted(t["kind"] for t in lib["tracks"]) == ["audio", "video"]
    assert lib["root"] == str(config.LIBRARY_DIR)
    # the same line again is skipped per kind
    assert service.enqueue("artist - song", "video")["existing"] == 1


def test_download_into_folder_lands_in_its_directory(fresh):
    rock = service.create_folder("Rock")
    nordic = service.create_folder("Nordic", rock["id"])
    service.enqueue("Wardruna - Helvegen", "audio", nordic["id"])
    run_queue()
    assert (config.LIBRARY_DIR / "Rock" / "Nordic" / "Wardruna - Helvegen.mp3").exists()


def test_move_track_moves_file_and_suffixes_clash(fresh):
    f = service.create_folder("Mix")
    (config.LIBRARY_DIR / "Mix" / "A - One.mp3").write_bytes(b"user's own file")
    service.enqueue("A - One")
    run_queue()
    tid = _ids()[0]
    service.move_track(tid, f["id"])
    assert _track(tid)["filename"] == "A - One (2).mp3"
    assert (config.LIBRARY_DIR / "Mix" / "A - One (2).mp3").exists()
    assert not (config.LIBRARY_DIR / "A - One.mp3").exists()
    service.move_track(tid, None)
    assert (config.LIBRARY_DIR / "A - One (2).mp3").exists()


def test_rename_and_move_folder_move_directories(fresh):
    a = service.create_folder("A")
    b = service.create_folder("B")
    service.enqueue("X - Song", "audio", a["id"])
    run_queue()
    service.rename_folder(a["id"], "Alpha")
    service.move_folder(a["id"], b["id"])
    assert (config.LIBRARY_DIR / "B" / "Alpha" / "X - Song.mp3").exists()
    assert service.list_library()["tracks"][0]["status"] == "done"


def test_folder_rules(fresh):
    a = service.create_folder("A")
    child = service.create_folder("Child", a["id"])
    with pytest.raises(service.Invalid):
        service.move_folder(a["id"], child["id"])  # into its own child
    with pytest.raises(service.Conflict):
        service.create_folder("a")  # names are case-insensitive, like macOS
    with pytest.raises(service.Invalid):
        service.create_folder("../..")
    assert (config.LIBRARY_DIR / "A" / "Child").is_dir()


def test_folder_depth_is_limited(fresh):
    parent = None
    for i in range(config.MAX_FOLDER_DEPTH):
        parent = service.create_folder(f"L{i}", parent)["id"]
    with pytest.raises(service.Invalid):
        service.create_folder("too deep", parent)


def test_delete_folder_moves_contents_up_and_keeps_files(fresh):
    a = service.create_folder("A")
    sub = service.create_folder("Sub", a["id"])
    service.enqueue("X - Song", "audio", a["id"])
    service.enqueue("Y - Song", "audio", sub["id"])
    run_queue()
    assert service.delete_folder(a["id"]) == {"tracks_moved": 1, "folders_moved": 1}
    assert (config.LIBRARY_DIR / "X - Song.mp3").exists()
    assert (config.LIBRARY_DIR / "Sub" / "Y - Song.mp3").exists()
    assert not (config.LIBRARY_DIR / "A").exists()
    assert {t["status"] for t in service.list_library()["tracks"]} == {"done"}


def test_delete_folder_refuses_when_a_subfolder_name_clashes_and_changes_nothing(fresh):
    service.create_folder("Sub")
    a = service.create_folder("A")
    service.create_folder("Sub", a["id"])
    with pytest.raises(service.Conflict):
        service.delete_folder(a["id"])
    assert (config.LIBRARY_DIR / "A" / "Sub").is_dir()
    assert len(service.list_library()["folders"]) == 3


def test_migration_from_v1_keeps_tracks_and_backs_up(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "library.db")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(db.MIGRATIONS[0] + "PRAGMA user_version = 1;")
    conn.execute("INSERT INTO tracks (query, query_key, status, filename, created_at, updated_at) "
                 "VALUES ('A - B', 'a b', 'done', 'A - B.mp3', 'x', 'x')")
    conn.commit()
    conn.close()
    db.migrate()
    db.migrate()  # idempotent
    with db.connect() as c:
        row = dict(c.execute("SELECT * FROM tracks").fetchone())
        assert c.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert (row["kind"], row["folder_id"], row["filename"]) == ("audio", None, "A - B.mp3")
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_migration_to_shared_folders_renames_same_named_video_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "library.db")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(db.MIGRATIONS[0] + db.MIGRATIONS[1] + db.MIGRATIONS[2] + "PRAGMA user_version = 3;")
    conn.executescript("""
        INSERT INTO folders (id, kind, parent_id, name, created_at, updated_at) VALUES
            (1, 'audio', NULL, 'Rock', 'x', 'x'), (2, 'video', NULL, 'rock', 'x', 'x'),
            (3, 'video', NULL, 'sport', 'x', 'x'), (4, 'video', 3, 'Rock', 'x', 'x');
        INSERT INTO tracks (kind, folder_id, query, query_key, status, created_at, updated_at)
            VALUES ('video', 4, 'A - B', 'a b', 'queued', 'x', 'x');
    """)
    conn.close()
    db.migrate()
    with db.connect() as c:
        names = {r["id"]: (r["parent_id"], r["name"]) for r in c.execute("SELECT * FROM folders")}
        assert c.execute("SELECT folder_id FROM tracks").fetchone()[0] == 4
        assert "kind" not in [r[1] for r in c.execute("PRAGMA table_info(folders)")]
    assert names == {1: (None, "Rock"), 2: (None, "rock (videos)"), 3: (None, "sport"), 4: (3, "Rock")}


def test_old_video_folder_is_moved_into_the_library_once(fresh):
    sport = service.create_folder("sport")
    service.enqueue("https://www.youtube.com/watch?v=abc", "video", sport["id"])
    run_queue()
    name = _track(_ids()[0])["filename"]
    lib_file = config.LIBRARY_DIR / "sport" / name
    old = config.LEGACY_VIDEO_DIR / "sport" / name  # where it was before folders were shared
    old.parent.mkdir(parents=True)
    lib_file.rename(old)
    (config.LEGACY_VIDEO_DIR / "unknown.mp4").write_bytes(b"not ours")
    assert service.list_library()["tracks"][0]["status"] == "missing"
    assert service.relocate_legacy_videos() == 1
    assert lib_file.read_bytes() == b"fake media"
    assert service.list_library()["tracks"][0]["status"] == "done"
    assert not (config.LEGACY_VIDEO_DIR / "sport").exists()          # emptied folders are removed
    assert (config.LEGACY_VIDEO_DIR / "unknown.mp4").exists()         # files the app does not know stay
    assert service.relocate_legacy_videos() == 0                      # idempotent
