"""Tiny JSON state file (theme, per-guild settings, re-rolls). Atomic writes, one lock."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path


class JsonStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict = {}
        try:
            self._data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self._data = {}

    def get(self, *keys: str, default=None):
        with self._lock:
            node = self._data
            for key in keys:
                if not isinstance(node, dict) or key not in node:
                    return default
                node = node[key]
            return node

    def set(self, *keys_and_value) -> None:
        *keys, value = keys_and_value
        with self._lock:
            node = self._data
            for key in keys[:-1]:
                node = node.setdefault(key, {})
            if keys:
                node[keys[-1]] = value
            self._save()

    def delete(self, *keys: str) -> None:
        with self._lock:
            node = self._data
            for key in keys[:-1]:
                node = node.get(key, {})
            node.pop(keys[-1], None)
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as handle:
            json.dump(self._data, handle, indent=1)
        os.replace(tmp, self.path)
