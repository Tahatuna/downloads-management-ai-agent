# Downloads

Version 1.0.0

## Overview

Downloads turns a list of songs into a tidy local library of mp3s and videos, then lets you play,
rate, tag and sort it in a small web app on your own computer. You paste `Artist - Title` lines or
links; it finds, downloads and converts them, and keeps its own information about each item
(thumbnails, tags, ratings, lists). Your media files are never modified.

It is also built for AI agents: searching, matching, downloading and converting are plain code, so an
agent only passes the list and reads one summary line, whether the list has 1 song or 100.

## Key Features

- **Download:** mp3 (192 kbps) or mp4 (H.264, 360p to 1080p). YouTube first, then SoundCloud, or the
  exact link you give. Songs you already have are skipped.
- **Library:** folders are real directories (drag and drop moves the file), lists are shortcuts, tags
  are free text, and every item has a thumbnail. Filter by music or videos, search, and see size,
  length and source in the Info panel.
- **Rating:** a heart adds one point per press, up to 10. Sort any view by rating.
- **Lists:** drag items in, reorder, play them one after another. A list never moves or copies files.
- **Player:** bar player and a full-screen player with a visualizer (bars, wave, ring), beat pulses and
  a rough BPM. Repeat the whole list or one song.
- **Light and dark theme**, following the system setting.

## Screenshots

Shown with sample data.

![Library view](docs/screenshots/library.jpg)

![List sorted by rating](docs/screenshots/list-by-rating.jpg)

![Item info, tags and rating](docs/screenshots/info.jpg)

![Full-screen player](docs/screenshots/player.jpg)

![Light theme](docs/screenshots/library-light.jpg)

## Technologies Used

- **Python 3.10+**, **FastAPI** and **uvicorn** (single worker) for the local server
- **SQLite** for the library database, with versioned migrations
- **yt-dlp** for search and download, **ffmpeg** for conversion
- **Vanilla JavaScript, HTML and CSS** for the UI (no framework, no build step)
- **zsh** scripts for control; an AppleScript applet and a LaunchAgent for the macOS extras
- **pytest**, **httpx** and **pyflakes** for tests and lint

## Project Structure

```
musicdl/
  api.py          HTTP routes
  access.py       Host, Origin and CSRF checks
  service.py      business rules: queue, download worker, folders, lists, tags
  downloader.py   yt-dlp and ffmpeg calls
  matching.py     picks the best search result (official audio wins, live and covers lose)
  db.py           SQLite schema and migrations (backed up before each one)
  thumbs.py       thumbnails, made once per item
  config.py       paths and settings (environment variables)
  applog.py       log file setup
  cli.py          short command line client for agents
  static/         the web UI (index.html, app.js, style.css)
scripts/          musicctl, makeshortcut, autostart
tests/            pytest suite (offline: yt-dlp is stubbed)
docs/screenshots/ README images
CLAUDE.md         notes for AI coding agents
.claude/skills/   the agent skill for downloading a list
```

## Installation

Requirements: macOS (Apple silicon is where it is built and tested), Python 3.10+, ffmpeg. The server,
library and player are plain Python and a browser, so Linux should work, but it is untested.

```bash
brew install ffmpeg
git clone <repository-url>
cd downloads-management-ai-agent
scripts/musicctl open    # first run creates .venv, installs the package, starts the server, opens the UI
```

## Environment Variables

No `.env` file and no secrets are needed. These optional variables are read from the environment:

| Variable | Default | Purpose |
|---|---|---|
| `MUSICDL_LIBRARY_DIR` | `~/Music/musicdl` | where mp3s and videos are stored |
| `MUSICDL_DATA_DIR` | `./data` | database, thumbnails, logs, backups |
| `MUSICDL_TRASH_DIR` | system Trash | where "Remove + file" moves files |
| `MUSICDL_PORT` | `8766` | local server port |
| `MUSICDL_PAUSE_S` | `2` | seconds between downloads |

## Running Locally

```bash
scripts/musicctl open                                   # start if needed and open http://127.0.0.1:8766
scripts/musicctl add songs.txt                          # queue a list (one per line) as mp3
scripts/musicctl add --video --quality 360 songs.txt    # as mp4, capped at 360p
scripts/musicctl wait                                   # wait, then print a one-line summary
scripts/musicctl stop                                   # also: start, restart, status, logs
```

## Available Scripts

| Script | What it does |
|---|---|
| `scripts/musicctl` | server control (`open`, `start`, `stop`, `restart`, `status-server`, `logs`) and agent commands (`add`, `wait`, `status`) |
| `scripts/makeshortcut [FOLDER]` | builds a double-clickable `Downloads.app` (macOS) |
| `scripts/autostart on \| off \| status` | starts the server at login (macOS LaunchAgent) |
| `.venv/bin/python -m pytest -q` | runs the tests (offline, temporary folders only) |
| `.venv/bin/python -m pyflakes musicdl tests` | lint |

## Security

- **Local and single-user.** The server binds to `127.0.0.1` only and has no login, so do not expose
  the port or bind it to a network address. Requests are checked for the Host header, a CSRF header
  and the Origin.
- **Safe by default.** Names are sanitised, SQL is parameterised, external programs run with fixed
  arguments and no shell, request sizes are limited, and the UI has a strict Content Security Policy
  with no inline script or style.
- **Your files stay untouched.** Tags, ratings and pictures live in SQLite; the database is backed up
  before every migration.
- **Keep yt-dlp and ffmpeg updated**, since they parse downloaded media:
  `.venv/bin/pip install -U yt-dlp && scripts/musicctl restart`.
- For personal use: downloading can break a site's terms or copyright law where you live.

To report a security issue, please use GitHub's private vulnerability reporting for this repository.

## Contributing

Issues and pull requests are welcome. Please branch from `main`, run the tests and lint before opening
a pull request, and use [Conventional Commits](https://www.conventionalcommits.org) for commit messages.

## License

[MIT](LICENSE)

## AI Usage & Development Process

This app was developed with the help of an AI coding assistant. It was used for code generation,
debugging, architecture decisions (such as the scored matching and the single background worker),
tests and documentation. Each change was reviewed and directed by the author, and checked by running
the test suite and the app itself.

AI Tool: Claude Code (Anthropic)
AI Model: Claude Sonnet and Claude Opus (Anthropic)
