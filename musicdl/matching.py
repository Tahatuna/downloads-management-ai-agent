"""Pure functions: parse a pasted list, normalise queries, pick results, build file names."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from . import config

_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_URL = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.I)
_SPACES = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^\w]+")
_FORBIDDEN_IN_NAME = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')

# usually not the studio version (unless the user asked for it)
UNWANTED = ("live", "canli", "cover", "karaoke", "instrumental", "8d", "slowed", "reverb", "sped up",
            "nightcore", "remix", "reaction", "tutorial", "lesson", "full album")


def is_url(line: str) -> bool:
    return bool(_URL.match(line))


def parse_list(text: str) -> tuple[list[str], int]:
    """Pasted text -> clean queries and the number of rejected lines (duplicates collapse)."""
    queries: list[str] = []
    seen: set[str] = set()
    rejected = 0
    for raw in text.splitlines():
        line = _SPACES.sub(" ", _BULLET.sub("", raw)).strip()
        if not line or line.startswith("#"):
            continue
        if len(line) > config.MAX_QUERY_CHARS or not query_key(line):
            rejected += 1
            continue
        key = query_key(line)
        if key not in seen:
            seen.add(key)
            queries.append(line)
    return queries, rejected


def query_key(query: str) -> str:
    """Same song written differently -> same key (case, accents, punctuation ignored)."""
    q = query.strip()
    if is_url(q):
        return q
    s = q.replace("ı", "i").replace("İ", "i").casefold()
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return _NON_WORD.sub(" ", s).replace("_", " ").strip()


def _words(text: str) -> set[str]:
    return set(query_key(text).split())


def score(entry: dict[str, Any], query: str, position: int, kind: str = "audio") -> float | None:
    """Score a result (higher is better); None = never pick. Video prefers the official video."""
    title = str(entry.get("title") or "")
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and not (
            config.MIN_TRACK_SECONDS <= duration <= config.MAX_TRACK_SECONDS):
        return None
    tkey, qkey = f" {query_key(title)} ", f" {query_key(query)} "
    s = -0.5 * position
    for word in UNWANTED:
        if f" {word} " in tkey and f" {word} " not in qkey:
            s -= 10
    qwords = _words(query)
    if qwords:
        s += 5 * len(qwords & _words(title + " " + str(entry.get("channel") or entry.get("uploader") or ""))) / len(qwords)
    channel = str(entry.get("channel") or entry.get("uploader") or "")
    topic = channel.endswith(" - Topic")  # YouTube's auto-generated official-audio channels
    if kind == "video":
        s += -3 if topic else 0
        if " official music video " in tkey or " official video " in tkey or " music video " in tkey:
            s += 3
        elif " official " in tkey:
            s += 1
        if " official audio " in tkey or " lyrics " in tkey or " lyric video " in tkey:
            s -= 2
        return s
    if topic:
        s += 3
    if "official audio" in tkey:
        s += 2
    elif "official" in tkey:
        s += 1
    return s


def pick(entries: list[dict[str, Any]], query: str, kind: str = "audio") -> dict[str, Any] | None:
    best, best_score = None, float("-inf")
    for i, e in enumerate(entries):
        sc = score(e, query, i, kind)
        if sc is not None and sc > best_score:
            best, best_score = e, sc
    return best


def display_name(query: str, info: dict[str, Any]) -> str:
    """File name from the user's line, else from the source metadata."""
    if not is_url(query) and " - " in query:
        return query
    artist = str(info.get("artist") or info.get("creator") or info.get("channel") or info.get("uploader") or "")
    artist = artist.removesuffix(" - Topic").split(",")[0].strip()
    track = str(info.get("track") or info.get("title") or query).strip()
    if artist and artist.casefold() not in track.casefold():
        return f"{artist} - {track}"
    return track


def safe_filename(name: str) -> str:
    """User or source text -> a safe file or folder name; ValueError if nothing is left."""
    s = _FORBIDDEN_IN_NAME.sub(" ", unicodedata.normalize("NFC", name))
    s = _SPACES.sub(" ", s).strip(" .")
    if s.lower().endswith((".mp3", ".mp4")):
        s = s[:-4].strip(" .")
    s = s[: config.MAX_NAME_CHARS].strip(" .")
    if not s:
        raise ValueError("Name is empty")
    return s
