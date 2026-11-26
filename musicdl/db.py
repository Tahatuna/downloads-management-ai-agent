"""SQLite storage: tracks, folders, tags, lists and ratings, with forward-only migrations."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from . import config

STATUSES = ("queued", "downloading", "done", "failed", "duplicate", "missing")

MIGRATIONS = [
    f"""
    CREATE TABLE tracks (
        id          INTEGER PRIMARY KEY,
        query       TEXT NOT NULL CHECK (length(query) BETWEEN 1 AND {config.MAX_QUERY_CHARS}),
        query_key   TEXT NOT NULL UNIQUE,
        status      TEXT NOT NULL CHECK (status IN {STATUSES!r}),
        source_url  TEXT,
        source_id   TEXT,
        title       TEXT,
        duration    INTEGER CHECK (duration IS NULL OR duration >= 0),
        filename    TEXT UNIQUE,
        dup_of      INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
        error       TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE INDEX tracks_status ON tracks(status);
    CREATE INDEX tracks_source ON tracks(source_id);
    """,
    # 2: kinds and folders; tracks is rebuilt to drop its old UNIQUE constraints
    f"""
    CREATE TABLE folders (
        id          INTEGER PRIMARY KEY,
        kind        TEXT NOT NULL CHECK (kind IN {config.KINDS!r}),
        parent_id   INTEGER REFERENCES folders(id) ON DELETE RESTRICT,
        name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND {config.MAX_NAME_CHARS}),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE UNIQUE INDEX folders_name ON folders(kind, ifnull(parent_id, 0), name COLLATE NOCASE);

    CREATE TABLE tracks_v2 (
        id          INTEGER PRIMARY KEY,
        kind        TEXT NOT NULL DEFAULT 'audio' CHECK (kind IN {config.KINDS!r}),
        folder_id   INTEGER REFERENCES folders(id) ON DELETE SET NULL,
        query       TEXT NOT NULL CHECK (length(query) BETWEEN 1 AND {config.MAX_QUERY_CHARS}),
        query_key   TEXT NOT NULL,
        status      TEXT NOT NULL CHECK (status IN {STATUSES!r}),
        source_url  TEXT,
        source_id   TEXT,
        title       TEXT,
        duration    INTEGER CHECK (duration IS NULL OR duration >= 0),
        filename    TEXT,
        dup_of      INTEGER REFERENCES tracks_v2(id) ON DELETE SET NULL,
        error       TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        UNIQUE (kind, query_key)
    );
    INSERT INTO tracks_v2 (id, kind, folder_id, query, query_key, status, source_url, source_id, title, duration,
                           filename, dup_of, error, created_at, updated_at)
        SELECT id, 'audio', NULL, query, query_key, status, source_url, source_id, title, duration,
               filename, dup_of, error, created_at, updated_at FROM tracks;
    DROP TABLE tracks;
    ALTER TABLE tracks_v2 RENAME TO tracks;
    CREATE INDEX tracks_status ON tracks(status);
    CREATE INDEX tracks_source ON tracks(kind, source_id);
    CREATE INDEX tracks_folder ON tracks(kind, folder_id);
    CREATE UNIQUE INDEX tracks_file ON tracks(kind, ifnull(folder_id, 0), filename COLLATE NOCASE)
        WHERE filename IS NOT NULL;
    """,
    # 3: chosen video quality (upper bound) and the height actually downloaded
    f"""
    ALTER TABLE tracks ADD COLUMN max_height INTEGER
        CHECK (max_height IS NULL OR max_height IN {config.VIDEO_HEIGHTS!r});
    ALTER TABLE tracks ADD COLUMN height INTEGER CHECK (height IS NULL OR height > 0);
    """,
]


def _v4_shared_folders(conn: sqlite3.Connection) -> None:
    """4: one shared folder tree; a clashing video folder gets a " (videos)" suffix."""
    taken: set[tuple[int, str]] = set()
    for fid, parent, name in conn.execute(
            "SELECT id, ifnull(parent_id, 0), name FROM folders ORDER BY kind = 'video', id").fetchall():
        new, n = name, 1
        while (parent, new.casefold()) in taken:
            n += 1
            new = f"{name} (videos)" if n == 2 else f"{name} (videos {n - 1})"
        taken.add((parent, new.casefold()))
        if new != name:
            conn.execute("UPDATE folders SET name=? WHERE id=?", (new, fid))
    for stmt in (
        f"""CREATE TABLE folders_v4 (
            id          INTEGER PRIMARY KEY,
            parent_id   INTEGER REFERENCES folders_v4(id) ON DELETE RESTRICT,
            name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND {config.MAX_NAME_CHARS + 20}),
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        )""",
        "INSERT INTO folders_v4 (id, parent_id, name, created_at, updated_at) "
        "SELECT id, parent_id, name, created_at, updated_at FROM folders",
        "DROP TABLE folders",
        "ALTER TABLE folders_v4 RENAME TO folders",
        "CREATE UNIQUE INDEX folders_name ON folders(ifnull(parent_id, 0), name COLLATE NOCASE)",
    ):
        conn.execute(stmt)


# 5: thumbnails, tags, and lists (playlists) of track shortcuts
_V5 = f"""
    ALTER TABLE tracks ADD COLUMN thumb TEXT CHECK (thumb IS NULL OR thumb IN ('ok', 'none'));

    CREATE TABLE tags (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(name) BETWEEN 1 AND {config.MAX_TAG_CHARS}),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE TABLE track_tags (
        track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
        tag_id      INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        created_at  TEXT NOT NULL,
        PRIMARY KEY (track_id, tag_id)
    );
    CREATE INDEX track_tags_tag ON track_tags(tag_id);

    CREATE TABLE playlists (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(name) BETWEEN 1 AND {config.MAX_NAME_CHARS}),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE TABLE playlist_items (
        id          INTEGER PRIMARY KEY,
        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
        track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
        position    INTEGER NOT NULL CHECK (position >= 0),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        UNIQUE (playlist_id, track_id)
    );
    CREATE INDEX playlist_items_track ON playlist_items(track_id);
"""

# 6: rating, 0 (not rated) to MAX_RATING points
_V6 = f"""
    ALTER TABLE tracks ADD COLUMN rating INTEGER NOT NULL DEFAULT 0
        CHECK (rating BETWEEN 0 AND {config.MAX_RATING});
"""

MIGRATIONS: list[str | Callable[[sqlite3.Connection], None]] = [*MIGRATIONS, _v4_shared_folders, _V5, _V6]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Short-lived connection: commit on success, roll back on error."""
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def backup(label: str) -> Path:
    """Consistent snapshot using SQLite's online backup API."""
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dst = config.BACKUP_DIR / f"library-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{label}.db"
    src = sqlite3.connect(config.DB_PATH)
    out = sqlite3.connect(dst)
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    dst.chmod(0o600)
    return dst


def migrate() -> None:
    """Run pending migrations once at start-up, backing up existing data first."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        version = c.execute("PRAGMA user_version").fetchone()[0]
    if version == len(MIGRATIONS):
        return
    if version > 0:
        backup(f"before-v{version + 1}")
    conn = sqlite3.connect(config.DB_PATH, timeout=10, isolation_level=None)
    try:
        # foreign keys off while tables are rebuilt, checked afterwards
        conn.execute("PRAGMA foreign_keys = OFF")
        for i, step in enumerate(MIGRATIONS[version:], start=version + 1):
            if isinstance(step, str):
                conn.executescript(f"BEGIN;\n{step}\nPRAGMA user_version = {i};\nCOMMIT;")
                continue
            conn.execute("BEGIN")
            try:
                step(conn)
                conn.execute(f"PRAGMA user_version = {i}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("foreign key check failed after migration")
    finally:
        conn.close()
