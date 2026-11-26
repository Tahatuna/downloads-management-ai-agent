import sqlite3

import pytest
from fastapi.testclient import TestClient

from musicdl import config, db, service
from musicdl.api import app
from tests.conftest import run_queue

H = {"X-Requested-With": "test"}


def _add(*lines):
    service.enqueue("\n".join(lines))
    run_queue()
    with db.connect() as c:
        return [r[0] for r in c.execute("SELECT id FROM tracks ORDER BY id")]


def _lib(tid):
    return next(t for t in service.list_library()["tracks"] if t["id"] == tid)


def test_new_items_are_unrated_and_the_rating_is_listed(fresh):
    tid = _add("A - One")[0]
    assert _lib(tid)["rating"] == 0
    assert service.set_rating(tid, 7) == 7
    assert _lib(tid)["rating"] == 7
    service.set_rating(tid, 0)  # clearing
    assert _lib(tid)["rating"] == 0


def test_rating_does_not_touch_updated_at_so_thumbnails_keep_their_url(fresh):
    tid = _add("A - One")[0]
    before = _lib(tid)["updated_at"]
    service.set_rating(tid, 3)
    assert _lib(tid)["updated_at"] == before


@pytest.mark.parametrize("bad", [-1, config.MAX_RATING + 1, 2.5, "7", True, None])
def test_ratings_outside_zero_to_ten_are_refused(fresh, bad):
    tid = _add("A - One")[0]
    with pytest.raises(service.Invalid):
        service.set_rating(tid, bad)
    assert _lib(tid)["rating"] == 0


def test_rating_a_missing_item_is_not_found(fresh):
    with pytest.raises(service.NotFound):
        service.set_rating(999, 5)


def test_the_database_itself_refuses_a_rating_over_ten(fresh):
    tid = _add("A - One")[0]
    with pytest.raises(sqlite3.IntegrityError):
        with db.connect() as c:
            c.execute("UPDATE tracks SET rating=11 WHERE id=?", (tid,))


def test_rating_survives_a_move_and_a_rename(fresh):
    tid = _add("A - One")[0]
    service.set_rating(tid, 9)
    folder = service.create_folder("Rock")
    service.move_track(tid, folder["id"])
    service.rename(tid, "Better")
    assert _lib(tid)["rating"] == 9


def test_migration_from_v5_gives_existing_items_zero_points(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "library.db")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    full = list(db.MIGRATIONS)
    monkeypatch.setattr(db, "MIGRATIONS", full[:5])  # the schema the real library had before ratings
    db.migrate()
    with db.connect() as c:
        c.execute("INSERT INTO tracks (query, query_key, status, filename, created_at, updated_at) "
                  "VALUES ('A - B', 'a b', 'done', 'A - B.mp3', 'x', 'x')")
    monkeypatch.setattr(db, "MIGRATIONS", full)
    db.migrate()
    db.migrate()  # idempotent
    with db.connect() as c:
        assert c.execute("SELECT rating FROM tracks").fetchone()[0] == 0
        assert c.execute("PRAGMA user_version").fetchone()[0] == len(full)
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1  # backed up before the change


def test_rating_over_http():
    with TestClient(app, base_url="http://127.0.0.1:8766") as c:
        c.post("/api/tracks", json={"text": "Artist - Song"}, headers=H)
        for _ in range(100):
            data = c.get("/api/library").json()
            if not data["busy"] and data["tracks"]:
                break
        tid = data["tracks"][0]["id"]
        assert c.put(f"/api/tracks/{tid}/rating", json={"rating": 4}, headers=H).json() == {"rating": 4}
        assert c.get("/api/library").json()["tracks"][0]["rating"] == 4
        assert c.put(f"/api/tracks/{tid}/rating", json={"rating": 11}, headers=H).status_code == 422
        assert c.put(f"/api/tracks/{tid}/rating", json={"rating": "x"}, headers=H).status_code == 422
        assert c.put(f"/api/tracks/{tid}/rating", json={"rating": 5}).status_code == 403  # CSRF header needed
        assert c.put("/api/tracks/999/rating", json={"rating": 5}, headers=H).status_code == 404
