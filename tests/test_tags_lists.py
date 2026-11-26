import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from musicdl import config, db, service, thumbs
from musicdl.api import app
from tests.conftest import run_queue

H = {"X-Requested-With": "test"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _add(*lines, kind="audio", folder_id=None):
    service.enqueue("\n".join(lines), kind, folder_id)
    run_queue()
    with db.connect() as c:
        return [r[0] for r in c.execute("SELECT id FROM tracks ORDER BY id")]


def _lib_track(tid):
    return next(t for t in service.list_library()["tracks"] if t["id"] == tid)


# ---------------------------------------------------------------- tags

def test_tags_are_cleaned_deduplicated_and_listed(fresh):
    tid = _add("A - Push")[0]
    out = service.set_tags(tid, ["push-up", "  diamond   push-up ", "Push-Up", "doğru postür", "tek<b>nik"])
    assert out == ["push-up", "diamond push-up", "doğru postür", "tek b nik"]
    assert _lib_track(tid)["tags"] == sorted(out, key=str.casefold)


def test_same_tag_on_two_items_is_one_tag_and_unused_tags_go(fresh):
    a, b = _add("A - One", "B - Two")
    service.set_tags(a, ["Sport"])
    assert service.set_tags(b, ["sport"]) == ["Sport"]  # the existing spelling wins
    service.set_tags(a, [])
    service.set_tags(b, ["other"])
    with db.connect() as c:
        assert [r[0] for r in c.execute("SELECT name FROM tags")] == ["other"]


@pytest.mark.parametrize("tags", [[""], ["x" * (config.MAX_TAG_CHARS + 1)],
                                  [f"t{i}" for i in range(config.MAX_TAGS_PER_TRACK + 1)]])
def test_bad_tags_are_refused(fresh, tags):
    tid = _add("A - One")[0]
    with pytest.raises(service.Invalid):
        service.set_tags(tid, tags)


def test_deleting_a_track_drops_its_tags_and_list_entries(fresh):
    tid = _add("A - One")[0]
    service.set_tags(tid, ["x"])
    pl = service.create_playlist("Morning")
    service.add_to_playlist(pl["id"], [tid])
    service.delete(tid, move_file_to_trash=False)
    lib = service.list_library()
    assert lib["playlists"] == [{"id": pl["id"], "name": "Morning", "track_ids": []}]
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM track_tags").fetchone()[0] == 0


# ---------------------------------------------------------------- lists

def test_list_holds_shortcuts_in_order_and_never_moves_files(fresh):
    sport = service.create_folder("sport")
    a, b, c = _add("A - One", "B - Two", "C - Three", folder_id=sport["id"])
    pl = service.create_playlist("Workout")
    assert service.add_to_playlist(pl["id"], [b, a]) == {"added": 2, "existing": 0}
    assert service.add_to_playlist(pl["id"], [a, c]) == {"added": 1, "existing": 1}
    assert service.list_library()["playlists"][0]["track_ids"] == [b, a, c]
    assert sorted(p.name for p in (config.LIBRARY_DIR / "sport").iterdir()) == \
        ["A - One.mp3", "B - Two.mp3", "C - Three.mp3"]

    service.reorder_playlist(pl["id"], [c, b, a])
    assert service.list_library()["playlists"][0]["track_ids"] == [c, b, a]
    service.remove_from_playlist(pl["id"], b)
    assert service.list_library()["playlists"][0]["track_ids"] == [c, a]
    assert _lib_track(b)["status"] == "done"  # still in the library


@pytest.mark.parametrize("order", [[1], [1, 2, 2], [1, 2, 99]])
def test_reorder_with_a_stale_or_wrong_set_is_refused(fresh, order):
    ids = _add("A - One", "B - Two")
    pl = service.create_playlist("L")
    service.add_to_playlist(pl["id"], ids)
    with pytest.raises(service.Conflict):
        service.reorder_playlist(pl["id"], order)
    assert service.list_library()["playlists"][0]["track_ids"] == ids


def test_list_names_and_delete(fresh):
    tid = _add("A - One")[0]
    pl = service.create_playlist("Chill")
    with pytest.raises(service.Conflict):
        service.create_playlist("chill")
    service.rename_playlist(pl["id"], "Chill out")
    service.add_to_playlist(pl["id"], [tid])
    service.delete_playlist(pl["id"])
    lib = service.list_library()
    assert lib["playlists"] == [] and lib["tracks"][0]["status"] == "done"
    with pytest.raises(service.NotFound):
        service.add_to_playlist(pl["id"], [tid])


# ---------------------------------------------------------------- thumbnails

@pytest.fixture
def picture(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    out = tmp_path / "pic.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360", "-frames:v", "1",
                    str(out)], check=True)
    return out


def test_site_picture_becomes_the_thumbnail(fresh, picture):
    fresh.picture = picture
    tid = _add("https://www.youtube.com/watch?v=abc", kind="video")[0]
    assert _lib_track(tid)["thumb"] == "ok"
    assert thumbs.path_for(tid).read_bytes()[:2] == b"\xff\xd8"  # jpeg
    with TestClient(app, base_url="http://127.0.0.1:8766") as client:
        r = client.get(f"/api/tracks/{tid}/thumb")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert r.headers["cache-control"] == "no-cache"


def test_no_picture_marks_none_and_backfill_tries_each_item_once(fresh):
    tid = _add("A - One")[0]
    assert _lib_track(tid)["thumb"] == "none"  # fake download has no picture and is not a real video
    with db.connect() as c:
        c.execute("UPDATE tracks SET thumb=NULL")  # as if downloaded before thumbnails existed
    assert service.backfill_thumbnails() == 0
    assert service.backfill_thumbnails() == 0
    assert len(fresh.thumb_fetches) == 1
    with pytest.raises(service.NotFound):
        service.thumb_path(tid)


@needs_ffmpeg
def test_backfill_uses_the_site_picture_for_old_items(fresh, picture):
    tid = _add("A - One")[0]
    with db.connect() as c:
        c.execute("UPDATE tracks SET thumb=NULL")
    fresh.picture = picture
    assert service.backfill_thumbnails() == 1
    assert service.thumb_path(tid).exists()


# ---------------------------------------------------------------- over HTTP

def test_tags_and_lists_over_http():
    with TestClient(app, base_url="http://127.0.0.1:8766") as c:
        tid = c.post("/api/tracks", json={"text": "Artist - Song"}, headers=H).json() and None
        for _ in range(100):
            data = c.get("/api/library").json()
            if not data["busy"] and data["tracks"]:
                break
        tid = data["tracks"][0]["id"]
        assert c.put(f"/api/tracks/{tid}/tags", json={"tags": ["a", "b"]}, headers=H).json() == {"tags": ["a", "b"]}
        assert c.put(f"/api/tracks/{tid}/tags", json={"tags": ["a"]}).status_code == 403  # CSRF header needed
        pl = c.post("/api/playlists", json={"name": "Mix"}, headers=H).json()
        assert c.post(f"/api/playlists/{pl['id']}/items", json={"track_ids": [tid]}, headers=H).json()["added"] == 1
        assert c.post(f"/api/playlists/{pl['id']}/order", json={"track_ids": []}, headers=H).status_code == 409
        assert c.delete(f"/api/playlists/{pl['id']}/items/{tid}", headers=H).status_code == 200
        lib = c.get("/api/library").json()
        assert lib["playlists"][0]["track_ids"] == [] and lib["tracks"][0]["tags"] == ["a", "b"]
