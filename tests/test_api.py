import time

from fastapi.testclient import TestClient

from musicdl.api import app

H = {"X-Requested-With": "test"}


def _client():
    return TestClient(app, base_url="http://127.0.0.1:8766")


def test_unknown_host_is_refused():
    with _client() as c:
        assert c.get("/api/library", headers={"Host": "evil.example"}).status_code == 421


def test_write_without_csrf_header_or_from_foreign_origin_is_refused():
    with _client() as c:
        assert c.post("/api/tracks", json={"text": "a - b"}).status_code == 403
        r = c.post("/api/tracks", json={"text": "a - b"}, headers={**H, "Origin": "http://evil.example"})
        assert r.status_code == 403


def test_add_list_is_downloaded_by_worker_and_listed():
    with _client() as c:
        r = c.post("/api/tracks", json={"text": "Artist - Song"}, headers=H)
        assert r.json()["added"] == 1
        for _ in range(50):
            data = c.get("/api/library").json()
            if not data["busy"]:
                break
            time.sleep(0.05)
        t = data["tracks"][0]
        assert t["status"] == "done" and t["filename"] == "Artist - Song.mp3"
        a = c.get(f"/api/tracks/{t['id']}/media")
        assert a.status_code == 200 and a.headers["content-type"] == "audio/mpeg"
        r = c.post(f"/api/tracks/{t['id']}/rename", json={"name": "New"}, headers=H)
        assert r.json() == {"filename": "New.mp3"}
        assert c.post("/api/tracks/999/rename", json={"name": "x"}, headers=H).status_code == 404


def test_security_headers_present():
    with _client() as c:
        r = c.get("/")
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert c.get("/api/library").headers["cache-control"] == "no-store"


def test_folders_and_video_over_http():
    with _client() as c:
        f = c.post("/api/folders", json={"name": "Klipler"}, headers=H).json()
        r = c.post("/api/tracks", json={"text": "Artist - Clip", "kind": "video", "folder_id": f["id"]}, headers=H)
        assert r.json()["added"] == 1
        for _ in range(50):
            data = c.get("/api/library").json()
            if not data["busy"]:
                break
            time.sleep(0.05)
        t = data["tracks"][0]
        assert (t["kind"], t["folder_id"], t["filename"]) == ("video", f["id"], "Artist - Clip.mp4")
        assert data["folders"] == [{"id": f["id"], "parent_id": None, "name": "Klipler"}]
        assert c.get(f"/api/tracks/{t['id']}/media").headers["content-type"] == "video/mp4"
        # any folder takes any kind
        a = c.post("/api/folders", json={"name": "Rock"}, headers=H).json()
        assert c.post(f"/api/tracks/{t['id']}/move", json={"folder_id": a["id"]}, headers=H).status_code == 200
        assert c.post("/api/tracks", json={"text": "x", "kind": "other"}, headers=H).status_code == 422


def test_ids_beyond_the_database_range_are_rejected_not_a_server_error():
    with _client() as c:
        assert c.get("/api/tracks/99999999999999999999/media").status_code == 422
        assert c.post("/api/folders", json={"name": "x", "parent_id": 2**70}, headers=H).status_code == 422
        assert c.post("/api/playlists/1/items", json={"track_ids": [2**70]}, headers=H).status_code == 422


def test_oversized_request_bodies_are_refused_before_they_are_read():
    with _client() as c:
        r = c.post("/api/tracks", content=b"x" * 2_000_000, headers={**H, "Content-Type": "application/json"})
        assert r.status_code == 413
