"""The run log: one rotating file every run appends to, one line per event.

    2026-12-01 22:03:05 run=20261201-220305 INFO scanned source=spotify playlist="Krissu 2023" songs=12 id=spotify:7fzF…

- `run=` is the same on every line of one run, so `grep run=<id>` shows one run.
- The first word after the level names the event (`scanned`, `resolved`,
  `downloaded`, …); the rest is `key=value` (logfmt): values with spaces,
  quotes or control characters are JSON-quoted, accents kept as-is.
- The file rotates only when a run starts, never mid-run, so one run never
  spans two files.
- Records from other libraries (spotipy, urllib3, py.warnings) are written as
  `lib=<logger> msg="…"`, and at WARNING and above also shown on the terminal,
  as Python showed them before this log existed: that is where spotipy prints
  the Spotify sign-in link when no browser opens.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config

PACKAGE_LOGGER = "yt_playlists"
_EVENT = "run_log_event"           # LogRecord attribute marking an `event()` line
_installed: list[logging.Handler] = []


def new_run_id(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y%m%d-%H%M%S")


def configure(
    path: Path,
    *,
    run_id: str,
    verbose: bool,
    max_bytes: int = config.RUN_LOG_MAX_BYTES,
    backups: int = config.RUN_LOG_BACKUPS,
) -> None:
    """Send every log record of this process to `path`; idempotent."""
    shutdown()
    path.parent.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(path, maxBytes=0, backupCount=backups, encoding="utf-8")
    if path.stat().st_size >= max_bytes:
        file_handler.doRollover()
    file_handler.setFormatter(_LineFormatter(run_id))

    terminal = _CurrentStderrHandler()
    terminal.setLevel(logging.WARNING)
    terminal.addFilter(lambda record: not _is_own(record))

    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    for handler in (file_handler, terminal):
        root.addHandler(handler)
        _installed.append(handler)
    logging.getLogger(PACKAGE_LOGGER).setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.captureWarnings(True)


def shutdown() -> None:
    """Undo `configure`: detach and close its handlers, reset its levels."""
    root = logging.getLogger()
    while _installed:
        handler = _installed.pop()
        root.removeHandler(handler)
        handler.close()
    logging.getLogger(PACKAGE_LOGGER).setLevel(logging.NOTSET)
    logging.captureWarnings(False)


def event(
    logger: logging.Logger,
    name: str,
    /,
    *,
    level: int = logging.INFO,
    exc_info: bool = False,
    **fields,
) -> None:
    line = f"{name} {format_fields(**fields)}".rstrip()
    logger.log(level, "%s", line, exc_info=exc_info, extra={_EVENT: True})


def format_fields(**fields) -> str:
    return " ".join(f"{key}={_format_value(value)}" for key, value in fields.items())


def _format_value(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.1f}"
    text = str(value)
    if text and all(ch.isprintable() and not ch.isspace() and ch not in '"=\\' for ch in text):
        return text
    return json.dumps(text, ensure_ascii=False)


def _is_own(record: logging.LogRecord) -> bool:
    return record.name == PACKAGE_LOGGER or record.name.startswith(PACKAGE_LOGGER + ".")


class _LineFormatter(logging.Formatter):
    def __init__(self, run_id: str):
        super().__init__(datefmt="%Y-%m-%d %H:%M:%S")
        self._run_id = run_id

    def format(self, record: logging.LogRecord) -> str:
        if getattr(record, _EVENT, False):
            body = record.getMessage()
        else:
            body = format_fields(lib=record.name, msg=record.getMessage())
        if record.exc_info:
            body += " " + format_fields(exc=self.formatException(record.exc_info))
        return f"{self.formatTime(record, self.datefmt)} run={self._run_id} {record.levelname} {body}"


class _CurrentStderrHandler(logging.StreamHandler):
    """Writes to whatever `sys.stderr` is when a record arrives, like Python's
    own last-resort handler, so rich's live dashboard can redirect it and draw
    the line above the progress bars instead of through them."""

    def __init__(self):
        super().__init__()
        self.setFormatter(logging.Formatter("%(message)s"))

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value):
        pass
