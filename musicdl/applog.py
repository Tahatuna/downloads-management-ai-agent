"""JSON-line log with size-based rotation."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler

from . import config

_LOG_BYTES = 1_000_000
_LOG_FILES = 3
_configured = False


class _JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        out = {"ts": self.formatTime(r, "%Y-%m-%dT%H:%M:%S"), "level": r.levelname, "src": r.name,
               "msg": r.getMessage()}
        out.update(getattr(r, "ctx", {}) or {})
        if r.exc_info:
            out["exc"] = self.formatException(r.exc_info)
        return json.dumps(out, ensure_ascii=False)


def get(name: str) -> logging.Logger:
    global _configured
    if not _configured:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(config.LOG_DIR / "app.log", maxBytes=_LOG_BYTES, backupCount=_LOG_FILES,
                                encoding="utf-8")
        h.setFormatter(_JsonFormatter())
        root = logging.getLogger("musicdl")
        root.addHandler(h)
        root.setLevel(logging.INFO)
        _configured = True
    return logging.getLogger(f"musicdl.{name}")
