"""HTTP routes: validate input, call the service, map domain errors to status codes."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, AsyncIterator, Literal

from fastapi import FastAPI, Path as PathParam
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import access, config, db, service

STATIC = Path(__file__).parent / "static"
MAX_LIST_CHARS = config.MAX_LINES_PER_REQUEST * (config.MAX_QUERY_CHARS + 2)
SQLITE_MAX_INT = 2**63 - 1  # a larger id would crash the query instead of being a 404
PathId = Annotated[int, PathParam(ge=1, le=SQLITE_MAX_INT)]
BodyId = Annotated[int, Field(ge=1, le=SQLITE_MAX_INT)]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.migrate()
    service.relocate_legacy_videos()
    service.worker.start()
    yield
    service.worker.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(access.AccessMiddleware)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

ERRORS = {service.NotFound: 404, service.Conflict: 409, service.Invalid: 422}
for _exc, _code in ERRORS.items():
    app.add_exception_handler(_exc, lambda _r, e, code=_code: JSONResponse({"detail": str(e)}, status_code=code))


Kind = Literal["audio", "video"]


class ListIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_LIST_CHARS)
    kind: Kind = "audio"
    folder_id: BodyId | None = None
    max_height: int | None = None  # video only: 360, 480, 720 or 1080


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=config.MAX_NAME_CHARS + 10)


class RetryIn(BaseModel):
    url: str | None = Field(default=None, max_length=2000)


class MoveTrackIn(BaseModel):
    folder_id: BodyId | None = None


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=config.MAX_NAME_CHARS + 10)
    parent_id: BodyId | None = None


class MoveFolderIn(BaseModel):
    parent_id: BodyId | None = None


class RatingIn(BaseModel):
    rating: int = Field(ge=0, le=config.MAX_RATING)


class TagsIn(BaseModel):
    tags: list[Annotated[str, Field(max_length=200)]] = Field(max_length=config.MAX_TAGS_PER_TRACK * 2)


class PlaylistIn(BaseModel):
    name: str = Field(min_length=1, max_length=config.MAX_NAME_CHARS + 10)


class TrackIdsIn(BaseModel):
    track_ids: list[BodyId] = Field(min_length=1, max_length=5000)


class OrderIn(BaseModel):
    track_ids: list[BodyId] = Field(max_length=5000)


class OpenIn(BaseModel):
    folder_id: BodyId | None = None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/library")
def library() -> dict:
    return service.list_library()


@app.get("/api/summary")
def summary() -> dict:
    return {**service.summary(), "busy": service.worker.busy()}


@app.post("/api/tracks")
def add(body: ListIn) -> dict:
    return service.enqueue(body.text, body.kind, body.folder_id, body.max_height)


@app.post("/api/tracks/{track_id}/rename")
def rename(track_id: PathId, body: NameIn) -> dict:
    return {"filename": service.rename(track_id, body.name)}


@app.post("/api/tracks/{track_id}/move")
def move_track(track_id: PathId, body: MoveTrackIn) -> dict:
    service.move_track(track_id, body.folder_id)
    return {"ok": True}


@app.post("/api/tracks/{track_id}/retry")
def retry(track_id: PathId, body: RetryIn) -> dict:
    service.retry(track_id, body.url)
    return {"ok": True}


@app.post("/api/tracks/{track_id}/cancel")
def cancel(track_id: PathId) -> dict:
    service.cancel(track_id)
    return {"ok": True}


@app.delete("/api/tracks/{track_id}")
def delete(track_id: PathId, file: bool = False) -> dict:
    service.delete(track_id, move_file_to_trash=file)
    return {"ok": True}


@app.post("/api/tracks/{track_id}/reveal")
def reveal(track_id: PathId) -> dict:
    service.reveal_track(track_id)
    return {"ok": True}


@app.get("/api/tracks/{track_id}/media")
def media(track_id: PathId) -> FileResponse:
    path, kind = service.media_path(track_id)
    return FileResponse(path, media_type="audio/mpeg" if kind == "audio" else "video/mp4")


@app.post("/api/folders")
def create_folder(body: FolderIn) -> dict:
    return service.create_folder(body.name, body.parent_id)


@app.post("/api/folders/{folder_id}/rename")
def rename_folder(folder_id: PathId, body: NameIn) -> dict:
    service.rename_folder(folder_id, body.name)
    return {"ok": True}


@app.post("/api/folders/{folder_id}/move")
def move_folder(folder_id: PathId, body: MoveFolderIn) -> dict:
    service.move_folder(folder_id, body.parent_id)
    return {"ok": True}


@app.delete("/api/folders/{folder_id}")
def delete_folder(folder_id: PathId) -> dict:
    return service.delete_folder(folder_id)


@app.post("/api/open-folder")
def open_folder(body: OpenIn) -> dict:
    service.open_folder(body.folder_id)
    return {"ok": True}


@app.get("/api/tracks/{track_id}/thumb")
def thumb(track_id: PathId) -> FileResponse:
    return FileResponse(service.thumb_path(track_id), media_type="image/jpeg")


@app.put("/api/tracks/{track_id}/rating")
def set_rating(track_id: PathId, body: RatingIn) -> dict:
    return {"rating": service.set_rating(track_id, body.rating)}


@app.put("/api/tracks/{track_id}/tags")
def set_tags(track_id: PathId, body: TagsIn) -> dict:
    return {"tags": service.set_tags(track_id, body.tags)}


@app.post("/api/playlists")
def create_playlist(body: PlaylistIn) -> dict:
    return service.create_playlist(body.name)


@app.post("/api/playlists/{playlist_id}/rename")
def rename_playlist(playlist_id: PathId, body: PlaylistIn) -> dict:
    service.rename_playlist(playlist_id, body.name)
    return {"ok": True}


@app.delete("/api/playlists/{playlist_id}")
def delete_playlist(playlist_id: PathId) -> dict:
    service.delete_playlist(playlist_id)
    return {"ok": True}


@app.post("/api/playlists/{playlist_id}/items")
def add_to_playlist(playlist_id: PathId, body: TrackIdsIn) -> dict:
    return service.add_to_playlist(playlist_id, body.track_ids)


@app.delete("/api/playlists/{playlist_id}/items/{track_id}")
def remove_from_playlist(playlist_id: PathId, track_id: PathId) -> dict:
    service.remove_from_playlist(playlist_id, track_id)
    return {"ok": True}


@app.post("/api/playlists/{playlist_id}/order")
def reorder_playlist(playlist_id: PathId, body: OrderIn) -> dict:
    service.reorder_playlist(playlist_id, body.track_ids)
    return {"ok": True}
