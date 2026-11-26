"""Command line client for the running server: add, wait, status.

Output is kept short on purpose, so an AI agent reads one line instead of a log.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

from . import config

BASE = f"http://{config.HOST}:{config.PORT}"
WAIT_POLL_S = 3
DEFAULT_WAIT_S = 3600


def _call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Requested-With": "musicdl-cli"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read(1_000_000))
    except urllib.error.HTTPError as e:
        detail = json.loads(e.read(10_000) or b"{}").get("detail", e.reason)
        sys.exit(f"error: {detail}")
    except urllib.error.URLError:
        sys.exit("error: server is not running (scripts/musicctl start)")


def _print_summary(s: dict) -> None:
    c = s["counts"]
    print(f"done {c['done']} | queued {c['queued'] + c['downloading']} | failed {c['failed']} | "
          f"duplicate {c['duplicate']} | missing {c['missing']}")
    for f in s["failed"]:
        print(f"  failed #{f['id']} ({f['kind']}): {f['query']} -- {f['error']}")


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "status"
    video = "--video" in argv
    args = [a for a in argv if a != "--video"]
    quality = None
    if "--quality" in args:
        i = args.index("--quality")
        try:
            quality = int(args[i + 1].rstrip("p"))
        except (IndexError, ValueError):
            sys.exit("error: --quality needs a number, e.g. --quality 360")
        del args[i:i + 2]
    if cmd == "add" and len(args) == 2:
        text = sys.stdin.read() if args[1] == "-" else open(args[1], encoding="utf-8").read()
        body = {"text": text, "kind": "video" if video else "audio"}
        if quality:
            body["max_height"] = quality
        r = _call("POST", "/api/tracks", body)
        print(f"queued {r['added']} new, {r['requeued']} retried | skipped {r['existing']} already in library"
              f" | {r['invalid']} invalid lines")
    elif cmd == "wait":
        deadline = time.monotonic() + (float(args[1]) if len(args) > 1 else DEFAULT_WAIT_S)
        while (s := _call("GET", "/api/summary"))["busy"] and time.monotonic() < deadline:
            time.sleep(WAIT_POLL_S)
        if s["busy"]:
            print("still working (timeout reached)")
        _print_summary(s)
    elif cmd == "status":
        _print_summary(_call("GET", "/api/summary"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
