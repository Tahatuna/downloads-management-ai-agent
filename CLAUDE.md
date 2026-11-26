# Music downloader: notes for AI coding agents

## What it is
Give it a list of songs: it finds each one (YouTube, then SoundCloud, or the exact link given), converts it to
mp3 (or downloads the video as mp4) and keeps one library you can play, rate, tag, sort into folders and lists,
and remove in a small local web UI.

## Purpose (read before designing anything)
The app is a media manager that keeps its own information, not a directory viewer. Pictures, tags, lists, info and
play history belong to the app (database and `data/`), linked to each item for display. The user's media files are
never changed to show something: an mp3 stays the same mp3 (no embedded art, no format change, no re-encoding).
Finder is not part of the workflow; everything the user needs to see is shown in the app.
Never add test items to the user's real library; if a live check needs one, ask first and offer to remove it after.

## Token budget (the main design goal)
The searching, matching, downloading and converting are plain code (yt-dlp + ffmpeg), not the agent.
When the user gives a song list, the agent does only this:
1. write the list to a file in the scratchpad (one song per line, as the user wrote it, no lookup),
2. `scripts/musicctl add [--video] <file>` then `scripts/musicctl wait` (run in the background if the list is
   long); `--video` downloads the music video as mp4 instead of mp3,
3. relay the one-line summary and the failed lines.
Do not search the web for songs, read `data/logs`, open the UI, or re-run downloads by hand. The library
already skips songs it has (same normalised line or same source video). For a failed or wrong match, ask the
user for a link and queue it: put the URL on its own line in the list, or use the UI's "Download from a link".

## Stack and running
- FastAPI + uvicorn (single worker, `127.0.0.1:8766`), SQLite `data/library.db`, vanilla JS UI in
  `musicdl/static/` (no build step). Needs `ffmpeg` (`brew install ffmpeg`).
- `scripts/musicctl {open|start|stop|restart|add|wait|status|logs}`.
- `scripts/makeshortcut` builds `~/Desktop/Downloads.app` (AppleScript applet running `musicctl open`, ring icon).
  `scripts/autostart {on|off|status}` is the start-at-login item (LaunchAgent `local.musicdl.server` → helper app that runs
  `musicctl start`; a LaunchAgent cannot run scripts under `~/Desktop` directly: macOS answers "Operation not permitted").
- mp3s and mp4 videos share one library folder, `~/Music/musicdl` (`MUSICDL_LIBRARY_DIR`), and one folder tree;
  folders are real directories (moving in the UI moves files on disk). The UI filters by kind (All/Music/Videos).
- Tags and lists (playlists) live only in the database (`tags`, `track_tags`, `playlists`, `playlist_items`); a list
  entry is a shortcut and never touches the file. The rating is `tracks.rating` (0 to `MAX_RATING` = 10, one point
  per heart press; the UI sends the absolute value, saves in order, and does not bump `updated_at`, which also
  versions the thumbnail URL). Thumbnails: `data/thumbs/<track id>.jpg`, `tracks.thumb`
  (NULL = not tried yet, then 'ok' or 'none'; each item is tried once).
  "Remove + file" moves the file to the system trash (`MUSICDL_TRASH_DIR`). Schema migrations back up `data/library.db` to `data/backups/`.
- Tests: `.venv/bin/python -m pytest -q` (offline: yt-dlp is stubbed; temp data/music/trash dirs).
- Restart the server after backend changes (`musicctl restart`).

## UI notes
- The CSP has no `'unsafe-inline'`: never put `style="…"` in generated markup; set styles through the CSSOM
  (`el.style.x = …`) or classes.
- HTML5 drag and drop works with the browser tool's mouse drag only without viewport emulation
  (`resize_window` sizes break it); under emulation verify by dispatching `DragEvent`s in the page instead.

## Deliberate choices
- No login: the server binds 127.0.0.1 only and checks the Host header, a CSRF header and the Origin.
- yt-dlp keeps its own default request headers: changing them breaks YouTube.
- Downloading is for personal use; respecting each platform's terms and copyright is up to the user.

## Updating yt-dlp
Sites change often; when many downloads fail with site errors, first try
`.venv/bin/pip install -U yt-dlp` and `musicctl restart`.
