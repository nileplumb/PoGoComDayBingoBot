from __future__ import annotations

import gzip
import json
import logging
import logging.handlers
import os
import shutil
from pathlib import Path

_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        payload.update({k: v for k, v in vars(record).items() if k not in _STANDARD})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class KeyValueFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extras = " ".join(f"{k}={v}" for k, v in vars(record).items() if k not in _STANDARD)
        base = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} {record.name}: {record.getMessage()}"
        text = f"{base} {extras}".rstrip()
        return f"{text}\n{self.formatException(record.exc_info)}" if record.exc_info else text


def _gzip_rotator(source: str, dest: str) -> None:
    """Rotated logs are compressed and the uncompressed copy removed."""
    with open(source, "rb") as src, gzip.open(dest, "wb") as out:
        shutil.copyfileobj(src, out)
    os.remove(source)


def file_handler(path: Path, max_mb: float, backups: int, formatter: logging.Formatter) -> logging.Handler:
    """A log file that never grows past max_mb: it rotates, gzips old files (bingo.log.1.gz ...) and keeps only `backups`
    of them, so total disk use is bounded by roughly max_mb x (backups + 1) before compression."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=int(max_mb * 1024 * 1024), backupCount=max(1, backups), encoding="utf-8"
    )
    handler.rotator = _gzip_rotator
    handler.namer = lambda name: name + ".gz"
    handler.setFormatter(formatter)
    return handler


def configure(level: str = "INFO", as_json: bool = False, log_file: str | None = None, max_mb: float = 5, backups: int = 5) -> None:
    formatter = JsonFormatter() if as_json else KeyValueFormatter()
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    handlers: list[logging.Handler] = [console]
    if log_file:
        handlers.append(file_handler(Path(log_file), max_mb, backups, formatter))
    root = logging.getLogger()
    for old in root.handlers[:]:
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)
