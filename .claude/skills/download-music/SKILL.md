---
name: download-music
description: Download a list of songs as mp3 (or as mp4 music videos) into the local library. Use when the user pastes or names songs or song links to download, convert to mp3/mp4, or add to the library.
---

Keep this cheap: the program does the searching and downloading, you only pass the list.

1. Write the songs to `$SCRATCHPAD/songs.txt`, one per line, exactly as the user gave them
   (links stay links). Do not look anything up.
2. Run `scripts/musicctl add <that file>`; it prints one line (queued / skipped / invalid).
   If the user wants the video (music video, mp4), run `scripts/musicctl add --video <that file>` instead;
   for both, run both commands. If they name a resolution, add `--quality 360|480|720|1080` after `--video`.
   Do not pick folders: new items land at the top level and the user sorts them in the UI.
3. Run `scripts/musicctl wait` in the background; you are notified when it ends. It prints one summary
   line plus one line per failed song.
4. Reply with that summary. For failures, offer: give a link for that song (add it as a new line or use
   "Download from a link" in the UI at http://127.0.0.1:8766, `scripts/musicctl open`).

Never read `data/logs`, the database or the music folder to report progress; `scripts/musicctl status` is enough.
