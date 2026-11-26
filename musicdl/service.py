"""Business rules: queue lists, download once in the background, organise files.

Nothing is downloaded twice: lines are keyed per kind, a repeated source video is a duplicate.
"""
from __future__ import annotations

import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import applog, config, db, downloader, matching, thumbs

log = applog.get("service")

WHERE_FROMS_ATTR = "com.apple.metadata:kMDItemWhereFroms"


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class Invalid(Exception):
    pass


def _check_kind(kind: str) -> str:
    if kind not in config.KINDS:
        raise Invalid("Unknown kind")
    return kind


def _clean_name(name: str) -> str:
    try:
        return matching.safe_filename(name)
    except ValueError as e:
        raise Invalid(str(e)) from None


# ---------------------------------------------------------------- paths

def _root() -> Path:
    return config.LIBRARY_DIR.resolve()


def _folders(c: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    return {r["id"]: r for r in c.execute("SELECT * FROM folders")}


def _chain(folders: dict[int, Any], folder_id: int | None) -> list[Any]:
    """Folder rows from the top level down to folder_id."""
    out: list[Any] = []
    fid = folder_id
    while fid is not None:
        if fid not in folders or len(out) > config.MAX_FOLDER_DEPTH:
            raise Invalid("Broken folder tree")
        out.append(folders[fid])
        fid = folders[fid]["parent_id"]
    return out[::-1]


def _dir(folders: dict[int, Any], folder_id: int | None) -> Path:
    """Canonical directory of a folder; anything outside the library folder is refused."""
    root = _root()
    p = root.joinpath(*(f["name"] for f in _chain(folders, folder_id))).resolve()
    if p != root and root not in p.parents:
        raise Invalid("Bad folder name")
    return p


def _file(folders: dict[int, Any], folder_id: int | None, filename: str) -> Path:
    base = _dir(folders, folder_id)
    p = (base / filename).resolve()
    if p.parent != base:
        raise Invalid("Bad file name")
    return p


def _track_path(c: sqlite3.Connection, row: Any) -> Path:
    return _file(_folders(c), row["folder_id"], row["filename"])


def _free_filename(c: sqlite3.Connection, kind: str, folder_id: int | None, stem: str,
                   exclude_id: int | None = None) -> str:
    """File name '<stem>.mp3', with a ' (2)' style suffix if the name is taken."""
    ext = config.EXTENSIONS[kind]
    taken = {r[0].casefold() for r in c.execute(
        "SELECT filename FROM tracks WHERE ifnull(folder_id,0)=ifnull(?,0) AND filename IS NOT NULL "
        "AND id<>ifnull(?,-1)", (folder_id, exclude_id))}
    base = _dir(_folders(c), folder_id)
    n = 1
    while True:
        name = f"{stem}{ext}" if n == 1 else f"{stem} ({n}){ext}"
        if name.casefold() not in taken and not (base / name).exists():
            return name
        n += 1


def _folder_or_none(c: sqlite3.Connection, folder_id: int | None) -> Any:
    if folder_id is None:
        return None
    row = c.execute("SELECT * FROM folders WHERE id=?", (folder_id,)).fetchone()
    if row is None:
        raise NotFound("No such folder")
    return row


# ---------------------------------------------------------------- queue

def enqueue(text: str, kind: str = "audio", folder_id: int | None = None,
            max_height: int | None = None) -> dict[str, int]:
    """Queue every line of a list. max_height (video only) caps the resolution, e.g. 360 for 360p."""
    _check_kind(kind)
    if max_height is not None and (kind != "video" or max_height not in config.VIDEO_HEIGHTS):
        raise Invalid(f"Quality must be one of {', '.join(f'{h}p' for h in config.VIDEO_HEIGHTS)} (videos only)")
    queries, rejected = matching.parse_list(text)
    if len(queries) > config.MAX_LINES_PER_REQUEST:
        raise Invalid(f"At most {config.MAX_LINES_PER_REQUEST} lines at once")
    added = existing = requeued = 0
    ts = db.now()
    with db.connect() as c:
        _folder_or_none(c, folder_id)
        for q in queries:
            key = matching.query_key(q)
            row = c.execute("SELECT id, status FROM tracks WHERE kind=? AND query_key=?", (kind, key)).fetchone()
            if row is None:
                c.execute("INSERT INTO tracks (kind, folder_id, query, query_key, status, max_height, created_at, "
                          "updated_at) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)",
                          (kind, folder_id, q, key, max_height, ts, ts))
                added += 1
            elif row["status"] in ("failed", "missing"):
                c.execute("UPDATE tracks SET status='queued', error=NULL, max_height=ifnull(?, max_height), "
                          "updated_at=? WHERE id=?", (max_height, ts, row["id"]))
                requeued += 1
            else:
                existing += 1
    if added or requeued:
        worker.wake()
    log.info("enqueue", extra={"ctx": {"kind": kind, "added": added, "requeued": requeued, "existing": existing,
                                       "rejected": rejected}})
    return {"added": added, "requeued": requeued, "existing": existing, "invalid": rejected}


def retry(track_id: int, url: str | None = None) -> None:
    url = (url or "").strip() or None
    if url and not matching.is_url(url):
        raise Invalid("Not a valid http(s) URL")
    with db.connect() as c:
        row = _get(c, track_id)
        if row["status"] in ("queued", "downloading"):
            raise Conflict("Already in the queue")
        if row["status"] == "done" and not url:
            raise Conflict("Already downloaded")
        if row["status"] == "done":  # replacing a wrong match: keep the old file recoverable
            _trash(_track_path(c, row))
        c.execute("UPDATE tracks SET status='queued', error=NULL, source_url=?, dup_of=NULL, filename=NULL, "
                  "thumb=NULL, updated_at=? WHERE id=?", (url, db.now(), track_id))
    thumbs.path_for(track_id).unlink(missing_ok=True)
    worker.wake()


def cancel(track_id: int) -> None:
    with db.connect() as c:
        row = _get(c, track_id)
        if row["status"] == "queued":
            c.execute("DELETE FROM tracks WHERE id=?", (track_id,))
            return
    if row["status"] == "downloading":
        worker.cancel(track_id)
        return
    raise Conflict("Not in the queue")


# ---------------------------------------------------------------- library

def _get(c: sqlite3.Connection, track_id: int) -> Any:
    row = c.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
    if row is None:
        raise NotFound("No such track")
    return row


def list_library() -> dict[str, Any]:
    """All tracks, folders and lists; the UI filters by kind and folder itself."""
    with db.connect() as c:
        folders = _folders(c)
        rows = [dict(r) for r in c.execute("SELECT * FROM tracks ORDER BY id DESC")]
        gone = []
        for r in rows:
            r["size"] = None
            if r["status"] != "done":
                continue
            try:
                r["size"] = _file(folders, r["folder_id"], r["filename"]).stat().st_size
            except FileNotFoundError:
                gone.append(r["id"])
                r["status"], r["error"] = "missing", "File not found in its folder"
        for tid in gone:  # renamed or deleted outside the app
            c.execute("UPDATE tracks SET status='missing', error='File not found in its folder', updated_at=? "
                      "WHERE id=?", (db.now(), tid))
        tags_of: dict[int, list[str]] = {}
        for tid, name in c.execute("SELECT tt.track_id, t.name FROM track_tags tt JOIN tags t ON t.id = tt.tag_id "
                                   "ORDER BY t.name COLLATE NOCASE"):
            tags_of.setdefault(tid, []).append(name)
        playlists = [{"id": p["id"], "name": p["name"], "track_ids": []}
                     for p in c.execute("SELECT id, name FROM playlists ORDER BY name COLLATE NOCASE")]
        by_id = {p["id"]: p for p in playlists}
        for pid, tid in c.execute("SELECT playlist_id, track_id FROM playlist_items ORDER BY playlist_id, position"):
            by_id[pid]["track_ids"].append(tid)
    for r in rows:
        r["progress"] = worker.progress.get(r["id"])
        r["tags"] = tags_of.get(r["id"], [])
    counts = {s: 0 for s in db.STATUSES}
    for r in rows:
        counts[r["status"]] += 1
    folder_list = sorted(({"id": f["id"], "parent_id": f["parent_id"], "name": f["name"]} for f in folders.values()),
                         key=lambda f: f["name"].casefold())
    # busy comes from the same rows, so it can never contradict them
    busy = counts["queued"] + counts["downloading"] > 0
    return {"folders": folder_list, "tracks": rows, "playlists": playlists, "summary": counts, "busy": busy,
            "root": str(config.LIBRARY_DIR)}


def summary() -> dict[str, Any]:
    with db.connect() as c:
        counts = dict(c.execute("SELECT status, count(*) FROM tracks GROUP BY status").fetchall())
        failed = [dict(r) for r in c.execute(
            "SELECT id, kind, query, error FROM tracks WHERE status='failed' ORDER BY id")]
    return {"counts": {s: counts.get(s, 0) for s in db.STATUSES}, "failed": failed}


def rename(track_id: int, new_name: str) -> str:
    stem = _clean_name(new_name)
    with db.connect() as c:
        row = _get(c, track_id)
        if row["status"] != "done":
            raise Conflict("Only downloaded tracks can be renamed")
        target = f"{stem}{config.EXTENSIONS[row['kind']]}"
        if target == row["filename"]:
            return target
        folders = _folders(c)
        src = _file(folders, row["folder_id"], row["filename"])
        dst = _file(folders, row["folder_id"], target)
        clash = c.execute("SELECT 1 FROM tracks WHERE ifnull(folder_id,0)=ifnull(?,0) "
                          "AND filename=? COLLATE NOCASE AND id<>?",
                          (row["folder_id"], target, track_id)).fetchone()
        # a case-only rename on a case-insensitive disk is the same file, not a clash
        if clash or (dst.exists() and target.casefold() != row["filename"].casefold()):
            raise Conflict(f'"{target}" already exists')
        c.execute("UPDATE tracks SET filename=?, updated_at=? WHERE id=?", (target, db.now(), track_id))
        src.rename(dst)  # last: if it fails, the row update is rolled back
    log.info("rename", extra={"ctx": {"id": track_id}})
    return target


def move_track(track_id: int, folder_id: int | None) -> None:
    """Move a track (and its file) to another folder; a taken name gets a ' (2)' suffix."""
    with db.connect() as c:
        row = _get(c, track_id)
        _folder_or_none(c, folder_id)
        if row["folder_id"] == folder_id:
            return
        if row["status"] == "downloading":
            raise Conflict("Wait until the download finishes")
        if row["status"] != "done":
            c.execute("UPDATE tracks SET folder_id=?, updated_at=? WHERE id=?", (folder_id, db.now(), track_id))
            return
        folders = _folders(c)
        src = _file(folders, row["folder_id"], row["filename"])
        stem = row["filename"][: -len(config.EXTENSIONS[row["kind"]])]
        target = _free_filename(c, row["kind"], folder_id, stem, exclude_id=track_id)
        dst = _file(folders, folder_id, target)
        c.execute("UPDATE tracks SET folder_id=?, filename=?, updated_at=? WHERE id=?",
                  (folder_id, target, db.now(), track_id))
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dst)


def _trash(src: Path) -> None:
    if not src.exists():
        return
    config.TRASH_DIR.mkdir(parents=True, exist_ok=True)
    dst = config.TRASH_DIR / src.name
    if dst.exists():
        dst = config.TRASH_DIR / f"{src.stem} {time.strftime('%H.%M.%S')}{src.suffix}"
    shutil.move(str(src), dst)


def delete(track_id: int, move_file_to_trash: bool) -> None:
    with db.connect() as c:
        row = _get(c, track_id)
        if row["status"] == "downloading":
            raise Conflict("Cancel the download first")
        c.execute("DELETE FROM tracks WHERE id=?", (track_id,))
        if move_file_to_trash and row["filename"]:
            _trash(_track_path(c, row))
    thumbs.path_for(track_id).unlink(missing_ok=True)
    log.info("delete", extra={"ctx": {"id": track_id, "file": move_file_to_trash}})


def media_path(track_id: int) -> tuple[Path, str]:
    with db.connect() as c:
        row = _get(c, track_id)
        if row["status"] != "done":
            raise NotFound("No file for this track")
        p = _track_path(c, row)
    if not p.exists():
        raise NotFound("File not found")
    return p, row["kind"]


def _file_manager(argv_mac: list[str], target: Path) -> None:
    """Open the system file manager: `open` on macOS, `xdg-open` elsewhere (fixed argv, no shell)."""
    if sys.platform == "darwin":
        argv = argv_mac
    elif shutil.which("xdg-open"):
        argv = ["xdg-open", str(target)]
    else:
        raise Invalid("Opening the file manager is not supported on this system")
    subprocess.run(argv, check=False, timeout=10)


def reveal_track(track_id: int) -> None:
    path = media_path(track_id)[0]
    _file_manager(["open", "-R", str(path)], path.parent)


def open_folder(folder_id: int | None) -> None:
    with db.connect() as c:
        _folder_or_none(c, folder_id)
        d = _dir(_folders(c), folder_id)
    d.mkdir(parents=True, exist_ok=True)
    _file_manager(["open", str(d)], d)


def thumb_path(track_id: int) -> Path:
    with db.connect() as c:
        row = _get(c, track_id)
    p = thumbs.path_for(track_id)
    if row["thumb"] != "ok" or not p.exists():
        raise NotFound("No picture for this item")
    return p


# ---------------------------------------------------------------- tags

_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")


def _clean_label(text: str, max_chars: int, what: str) -> str:
    """Plain single-line text: no control chars or angle brackets, length-limited."""
    label = " ".join(_CONTROL.sub(" ", str(text)).split())
    if not label:
        raise Invalid(f"{what} cannot be empty")
    if len(label) > max_chars:
        raise Invalid(f"{what} is too long (at most {max_chars} characters)")
    return label


def set_rating(track_id: int, rating: int) -> int:
    """Set the points (0 to MAX_RATING). The UI sends the absolute value.
    updated_at stays untouched: it also versions the thumbnail URL."""
    if isinstance(rating, bool) or not isinstance(rating, int) or not 0 <= rating <= config.MAX_RATING:
        raise Invalid(f"Rating must be a whole number from 0 to {config.MAX_RATING}")
    with db.connect() as c:
        _get(c, track_id)
        c.execute("UPDATE tracks SET rating=? WHERE id=?", (rating, track_id))
    return rating


def set_tags(track_id: int, names: list[str]) -> list[str]:
    """Replace a track's tags (case-insensitive, first spelling kept); unused tags are removed."""
    clean: list[str] = []
    for n in names:
        tag = _clean_label(n, config.MAX_TAG_CHARS, "A tag")
        if tag.casefold() not in {t.casefold() for t in clean}:
            clean.append(tag)
    if len(clean) > config.MAX_TAGS_PER_TRACK:
        raise Invalid(f"At most {config.MAX_TAGS_PER_TRACK} tags per item")
    ts = db.now()
    with db.connect() as c:
        _get(c, track_id)
        c.execute("DELETE FROM track_tags WHERE track_id=?", (track_id,))
        out = []
        for tag in clean:
            row = c.execute("SELECT id, name FROM tags WHERE name=? COLLATE NOCASE", (tag,)).fetchone()
            tag_id = row["id"] if row else c.execute(
                "INSERT INTO tags (name, created_at, updated_at) VALUES (?,?,?)", (tag, ts, ts)).lastrowid
            out.append(row["name"] if row else tag)
            c.execute("INSERT INTO track_tags (track_id, tag_id, created_at) VALUES (?,?,?)", (track_id, tag_id, ts))
        c.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM track_tags)")
    return out


# ---------------------------------------------------------------- lists (playlists)
# A list holds shortcuts: adding or removing an item never touches its file.

def _get_playlist(c: sqlite3.Connection, playlist_id: int) -> Any:
    row = c.execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
    if row is None:
        raise NotFound("No such list")
    return row


def _playlist_name_taken(c: sqlite3.Connection, name: str, exclude_id: int | None) -> bool:
    return c.execute("SELECT 1 FROM playlists WHERE name=? COLLATE NOCASE AND id<>ifnull(?,-1)",
                     (name, exclude_id)).fetchone() is not None


def create_playlist(name: str) -> dict[str, Any]:
    name = _clean_label(name, config.MAX_NAME_CHARS, "The list name")
    ts = db.now()
    with db.connect() as c:
        if _playlist_name_taken(c, name, None):
            raise Conflict(f'A list named "{name}" already exists')
        pid = c.execute("INSERT INTO playlists (name, created_at, updated_at) VALUES (?,?,?)",
                        (name, ts, ts)).lastrowid
    return {"id": pid, "name": name, "track_ids": []}


def rename_playlist(playlist_id: int, name: str) -> None:
    name = _clean_label(name, config.MAX_NAME_CHARS, "The list name")
    with db.connect() as c:
        _get_playlist(c, playlist_id)
        if _playlist_name_taken(c, name, playlist_id):
            raise Conflict(f'A list named "{name}" already exists')
        c.execute("UPDATE playlists SET name=?, updated_at=? WHERE id=?", (name, db.now(), playlist_id))


def delete_playlist(playlist_id: int) -> None:
    """Deletes the list and its shortcuts only; the items stay in the library."""
    with db.connect() as c:
        _get_playlist(c, playlist_id)
        c.execute("DELETE FROM playlists WHERE id=?", (playlist_id,))


def add_to_playlist(playlist_id: int, track_ids: list[int]) -> dict[str, int]:
    """Append items at the end; an item already in the list is skipped (a list holds each item once)."""
    ts = db.now()
    added = existing = 0
    with db.connect() as c:
        _get_playlist(c, playlist_id)
        pos = c.execute("SELECT ifnull(max(position) + 1, 0) FROM playlist_items WHERE playlist_id=?",
                        (playlist_id,)).fetchone()[0]
        for tid in dict.fromkeys(track_ids):
            _get(c, tid)
            if c.execute("SELECT 1 FROM playlist_items WHERE playlist_id=? AND track_id=?",
                         (playlist_id, tid)).fetchone():
                existing += 1
                continue
            c.execute("INSERT INTO playlist_items (playlist_id, track_id, position, created_at, updated_at) "
                      "VALUES (?,?,?,?,?)", (playlist_id, tid, pos, ts, ts))
            pos += 1
            added += 1
        c.execute("UPDATE playlists SET updated_at=? WHERE id=?", (ts, playlist_id))
    return {"added": added, "existing": existing}


def remove_from_playlist(playlist_id: int, track_id: int) -> None:
    with db.connect() as c:
        _get_playlist(c, playlist_id)
        if c.execute("DELETE FROM playlist_items WHERE playlist_id=? AND track_id=?",
                     (playlist_id, track_id)).rowcount == 0:
            raise NotFound("That item is not in this list")
        c.execute("UPDATE playlists SET updated_at=? WHERE id=?", (db.now(), playlist_id))


def reorder_playlist(playlist_id: int, track_ids: list[int]) -> None:
    """Set the whole order; the ids must match the list exactly, otherwise Conflict."""
    ts = db.now()
    with db.connect() as c:
        _get_playlist(c, playlist_id)
        current = [r[0] for r in c.execute("SELECT track_id FROM playlist_items WHERE playlist_id=?",
                                           (playlist_id,))]
        if len(track_ids) != len(set(track_ids)) or set(track_ids) != set(current):
            raise Conflict("The list changed meanwhile; reload and try again")
        for pos, tid in enumerate(track_ids):
            c.execute("UPDATE playlist_items SET position=?, updated_at=? WHERE playlist_id=? AND track_id=?",
                      (pos, ts, playlist_id, tid))
        c.execute("UPDATE playlists SET updated_at=? WHERE id=?", (ts, playlist_id))


# ---------------------------------------------------------------- folders

def _depth_below(folders: dict[int, Any], folder_id: int) -> int:
    """Levels in folder_id's subtree, itself included."""
    kids = [f for f in folders.values() if f["parent_id"] == folder_id]
    return 1 + max((_depth_below(folders, k["id"]) for k in kids), default=0)


def _name_taken(c: sqlite3.Connection, parent_id: int | None, name: str, exclude_id: int | None) -> bool:
    return c.execute("SELECT 1 FROM folders WHERE ifnull(parent_id,0)=ifnull(?,0) "
                     "AND name=? COLLATE NOCASE AND id<>ifnull(?,-1)",
                     (parent_id, name, exclude_id)).fetchone() is not None


def create_folder(name: str, parent_id: int | None = None) -> dict[str, Any]:
    name = _clean_name(name)
    with db.connect() as c:
        _folder_or_none(c, parent_id)
        folders = _folders(c)
        if len(_chain(folders, parent_id)) >= config.MAX_FOLDER_DEPTH:
            raise Invalid(f"Folders can be nested at most {config.MAX_FOLDER_DEPTH} levels deep")
        if _name_taken(c, parent_id, name, None):
            raise Conflict(f'A folder named "{name}" already exists here')
        ts = db.now()
        fid = c.execute("INSERT INTO folders (parent_id, name, created_at, updated_at) VALUES (?,?,?,?)",
                        (parent_id, name, ts, ts)).lastrowid
        # an existing directory with this name (made in Finder) is adopted as is
        _dir(_folders(c), fid).mkdir(parents=True, exist_ok=True)
    return {"id": fid, "parent_id": parent_id, "name": name}


def _get_folder(c: sqlite3.Connection, folder_id: int) -> Any:
    row = c.execute("SELECT * FROM folders WHERE id=?", (folder_id,)).fetchone()
    if row is None:
        raise NotFound("No such folder")
    return row


def _move_dir(src: Path, dst: Path) -> None:
    if src == dst:
        return
    if dst.exists() and src.as_posix().casefold() != dst.as_posix().casefold():
        raise Conflict(f'"{dst.name}" already exists in the destination on disk')
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
    else:
        dst.mkdir(parents=True, exist_ok=True)


def rename_folder(folder_id: int, name: str) -> None:
    name = _clean_name(name)
    with db.connect() as c:
        f = _get_folder(c, folder_id)
        if name == f["name"]:
            return
        if _name_taken(c, f["parent_id"], name, folder_id):
            raise Conflict(f'A folder named "{name}" already exists here')
        src = _dir(_folders(c), folder_id)
        c.execute("UPDATE folders SET name=?, updated_at=? WHERE id=?", (name, db.now(), folder_id))
        _move_dir(src, _dir(_folders(c), folder_id))


def move_folder(folder_id: int, parent_id: int | None) -> None:
    with db.connect() as c:
        f = _get_folder(c, folder_id)
        if f["parent_id"] == parent_id:
            return
        _folder_or_none(c, parent_id)
        folders = _folders(c)
        if any(x["id"] == folder_id for x in _chain(folders, parent_id)):
            raise Invalid("A folder cannot go inside itself")
        if len(_chain(folders, parent_id)) + _depth_below(folders, folder_id) > config.MAX_FOLDER_DEPTH:
            raise Invalid(f"Folders can be nested at most {config.MAX_FOLDER_DEPTH} levels deep")
        if _name_taken(c, parent_id, f["name"], folder_id):
            raise Conflict(f'A folder named "{f["name"]}" already exists there')
        src = _dir(folders, folder_id)
        c.execute("UPDATE folders SET parent_id=?, updated_at=? WHERE id=?", (parent_id, db.now(), folder_id))
        _move_dir(src, _dir(_folders(c), folder_id))


def delete_folder(folder_id: int) -> dict[str, int]:
    """Remove a folder; its tracks and sub-folders move up one level (nothing is deleted with it)."""
    with db.connect() as c:
        f = _get_folder(c, folder_id)
        parent = f["parent_id"]
        if c.execute("SELECT 1 FROM tracks WHERE folder_id=? AND status='downloading'", (folder_id,)).fetchone():
            raise Conflict("A download into this folder is running; try again when it finishes")
        subs = c.execute("SELECT * FROM folders WHERE parent_id=?", (folder_id,)).fetchall()
        for s in subs:  # check every clash before touching anything
            if _name_taken(c, parent, s["name"], s["id"]):
                raise Conflict(f'Cannot move sub-folder "{s["name"]}" up: the name is taken there')
    with db.connect() as c:
        tracks = c.execute("SELECT id FROM tracks WHERE folder_id=?", (folder_id,)).fetchall()
    for t in tracks:
        move_track(t["id"], parent)
    for s in subs:
        move_folder(s["id"], parent)
    with db.connect() as c:
        d = _dir(_folders(c), folder_id)
        c.execute("DELETE FROM folders WHERE id=?", (folder_id,))
    leftovers = [p for p in d.iterdir() if p.name != ".DS_Store"] if d.exists() else []
    if d.exists() and not leftovers:
        shutil.rmtree(d)
    elif leftovers:  # files the app does not know about stay where they are
        log.warning("folder directory kept: not empty", extra={"ctx": {"folder": folder_id, "items": len(leftovers)}})
    return {"tracks_moved": len(tracks), "folders_moved": len(subs)}


# ---------------------------------------------------------------- legacy video folder

def _remove_empty_dirs(top: Path) -> None:
    for d in sorted((p for p in top.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True) + [top]:
        junk = [p for p in d.iterdir() if p.name == ".DS_Store"]
        if len(junk) == len(list(d.iterdir())):
            for j in junk:
                j.unlink()
            d.rmdir()


def relocate_legacy_videos() -> int:
    """Move videos from the old separate video folder into the library once (idempotent)."""
    legacy = config.LEGACY_VIDEO_DIR.expanduser().resolve()
    if not legacy.is_dir() or legacy == _root():
        return 0
    moved = 0
    with db.connect() as c:
        folders = _folders(c)
        for f in folders:  # every folder exists in the library folder, even an empty one
            _dir(folders, f).mkdir(parents=True, exist_ok=True)
        for row in c.execute("SELECT * FROM tracks WHERE kind='video' AND filename IS NOT NULL").fetchall():
            dst = _file(folders, row["folder_id"], row["filename"])
            if dst.exists():
                continue
            rel = dst.relative_to(_root())
            src = legacy / rel
            if not src.is_file():  # a folder renamed by the v4 migration: find the file by its unique name
                hits = [p for p in legacy.rglob(row["filename"]) if p.is_file()]
                if len(hits) != 1:
                    continue
                src = hits[0]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), dst)
            if row["status"] == "missing":
                c.execute("UPDATE tracks SET status='done', error=NULL, updated_at=? WHERE id=?", (db.now(), row["id"]))
            moved += 1
    if moved:
        try:
            _remove_empty_dirs(legacy)
        except OSError as e:  # a leftover empty folder is harmless
            log.warning("old video folder kept", extra={"ctx": {"error": str(e)[:200]}})
        log.info("videos moved into the library folder", extra={"ctx": {"count": moved}})
    return moved


# ---------------------------------------------------------------- worker

class Worker:
    """One background thread, one download at a time; sleeps on an Event while idle."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._stop = False
        self._cancel_id: int | None = None
        self._thread: threading.Thread | None = None
        self.progress: dict[int, float] = {}

    def start(self) -> None:
        with db.connect() as c:  # a crash mid-download leaves rows in 'downloading'
            c.execute("UPDATE tracks SET status='queued' WHERE status='downloading'")
        shutil.rmtree(config.WORK_DIR, ignore_errors=True)
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="downloader", daemon=True)
        self._thread.start()
        self.wake()

    def stop(self) -> None:
        self._stop = True
        self._event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def wake(self) -> None:
        self._event.set()

    def cancel(self, track_id: int) -> None:
        self._cancel_id = track_id

    def cancelled(self, track_id: int) -> bool:
        return self._cancel_id == track_id

    def busy(self) -> bool:
        with db.connect() as c:
            return c.execute("SELECT 1 FROM tracks WHERE status IN ('queued','downloading') LIMIT 1").fetchone() \
                is not None

    def _run(self) -> None:
        while not self._stop:
            self._event.wait()
            self._event.clear()
            while not self._stop:
                with db.connect() as c:
                    row = c.execute("SELECT * FROM tracks WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
                    if row is None:
                        break
                    c.execute("UPDATE tracks SET status='downloading', updated_at=? WHERE id=?", (db.now(), row["id"]))
                try:
                    process(dict(row), self)
                except Exception:  # never let one track kill the worker
                    log.exception("worker error", extra={"ctx": {"id": row["id"]}})
                    _finish(row["id"], status="failed", error="Internal error (see logs)")
                self.progress.pop(row["id"], None)
                self._cancel_id = None
                if config.PAUSE_BETWEEN_DOWNLOADS_S:
                    time.sleep(config.PAUSE_BETWEEN_DOWNLOADS_S)
            try:
                backfill_thumbnails(lambda: self._stop)
            except Exception:
                log.exception("thumbnail backfill error")


def _finish(track_id: int, **fields: Any) -> None:
    fields["updated_at"] = db.now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with db.connect() as c:
        c.execute(f"UPDATE tracks SET {cols} WHERE id=?", (*fields.values(), track_id))


def mark_source(path: Path, url: str) -> None:
    """Write the source URL as macOS "Where from" metadata (best effort)."""
    if sys.platform != "darwin" or not matching.is_url(url):
        return
    value = plistlib.dumps([url], fmt=plistlib.FMT_BINARY).hex()
    try:  # fixed argv, no shell; the URL is passed as hex data
        subprocess.run(["xattr", "-wx", WHERE_FROMS_ATTR, value, str(path)], check=True, timeout=10,
                       capture_output=True)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("could not record source URL", extra={"ctx": {"error": str(e)[:200]}})


def _make_thumb(tid: int, kind: str, media: Path, duration: Any, image: Path | None) -> bool:
    """Best effort: a missing picture only means the type icon is shown."""
    dst = thumbs.path_for(tid)
    ok = bool(image and thumbs.from_image(image, dst))
    if not ok and kind == "video":
        ok = thumbs.from_video(media, dst, int(duration) if isinstance(duration, (int, float)) else None)
    _finish(tid, thumb="ok" if ok else "none")
    return ok


def backfill_thumbnails(should_stop: Callable[[], bool] = lambda: False) -> int:
    """Make pictures for items downloaded before thumbnails existed, once per item."""
    made = 0
    while not should_stop():
        with db.connect() as c:
            if c.execute("SELECT 1 FROM tracks WHERE status='queued' LIMIT 1").fetchone():
                return made  # downloads go first
            row = c.execute("SELECT * FROM tracks WHERE status='done' AND thumb IS NULL ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return made
            media = _track_path(c, row)
        work = config.WORK_DIR / f"thumb-{row['id']}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            image = None
            if row["source_url"]:
                try:
                    image = downloader.fetch_thumbnail(row["source_url"], work)
                except Exception as e:  # site errors: fall back to a frame of the video, or no picture
                    log.warning("thumbnail fetch failed", extra={"ctx": {"id": row["id"],
                                                                         "error": downloader.short_error(e)}})
            made += _make_thumb(row["id"], row["kind"], media, row["duration"], image)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if config.PAUSE_BETWEEN_DOWNLOADS_S:
            time.sleep(config.PAUSE_BETWEEN_DOWNLOADS_S)
    return made


def _source_id(info: dict[str, Any]) -> str | None:
    if info.get("extractor_key") and info.get("id"):
        return f"{info['extractor_key']}:{info['id']}"
    return None


def process(row: dict[str, Any], w: Worker) -> None:
    tid, kind = row["id"], row["kind"]
    work = config.WORK_DIR / str(tid)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        url = row["source_url"] or downloader.resolve(row["query"], kind)
        _finish(tid, source_url=url)
        info, media = downloader.download(url, work, kind, max_height=row.get("max_height"),
                                          on_progress=lambda p: w.progress.__setitem__(tid, p),
                                          should_cancel=lambda: w.cancelled(tid))
        sid = _source_id(info)
        with db.connect() as c:
            dup = c.execute("SELECT id FROM tracks WHERE kind=? AND source_id=? AND status='done' AND id<>?",
                            (kind, sid, tid)).fetchone() if sid else None
            if dup:
                c.execute("UPDATE tracks SET status='duplicate', source_id=?, dup_of=?, title=?, error=NULL, "
                          "updated_at=? WHERE id=?", (sid, dup["id"], info.get("title"), db.now(), tid))
                return
            # the folder may have been deleted while downloading (folder_id is then NULL)
            folder_id = c.execute("SELECT folder_id FROM tracks WHERE id=?", (tid,)).fetchone()["folder_id"]
            stem = matching.safe_filename(matching.display_name(row["query"], info))
            filename = _free_filename(c, kind, folder_id, stem, exclude_id=tid)
            dst = _file(_folders(c), folder_id, filename)
            duration = info.get("duration")
            height = info.get("height") if kind == "video" else None
            c.execute("UPDATE tracks SET status='done', source_id=?, title=?, duration=?, height=?, filename=?, "
                      "error=NULL, updated_at=? WHERE id=?",
                      (sid, str(info.get("title") or "")[:300] or None,
                       int(duration) if isinstance(duration, (int, float)) else None,
                       int(height) if isinstance(height, int) and height > 0 else None, filename, db.now(), tid))
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(media), dst)
        mark_source(dst, url)
        _make_thumb(tid, kind, dst, info.get("duration"), thumbs.find_image(work))
        log.info("downloaded", extra={"ctx": {"id": tid, "kind": kind, "source": sid}})
    except downloader.Cancelled:
        with db.connect() as c:
            c.execute("DELETE FROM tracks WHERE id=?", (tid,))
    except downloader.DownloadError as e:
        _finish(tid, status="failed", error=str(e)[:200])
    except Exception as e:  # yt-dlp raises its own error types for site problems
        log.warning("download failed", extra={"ctx": {"id": tid, "error": downloader.short_error(e)}})
        _finish(tid, status="failed", error=downloader.short_error(e))
    finally:
        shutil.rmtree(work, ignore_errors=True)


worker = Worker()
