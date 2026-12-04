"""Polite HTTP: robots.txt, per-host rate limiting, retries with backoff, on-disk cache."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
import urllib.robotparser
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)


class HttpError(Exception):
    pass


class NotFoundError(HttpError):
    pass


class RobotsDisallowed(HttpError):
    pass


@dataclass
class Body:
    data: bytes
    validators: dict = field(default_factory=dict)


class HttpClient:
    def __init__(
        self,
        user_agent: str,
        cache_dir: Path,
        session: requests.Session | None = None,
        ttl_s: int = 6 * 3600,
        negative_ttl_s: int = 6 * 3600,
        min_interval_s: float = 2.0,
        retries: int = 3,
        backoff_s: float = 1.5,
        timeout_s: float = 20.0,
        sleep=time.sleep,
        now=time.time,
    ) -> None:
        self.user_agent = user_agent
        self.cache_dir = Path(cache_dir) / "http"
        self.session = session or requests.Session()
        self.ttl_s = ttl_s
        self.negative_ttl_s = negative_ttl_s
        self.min_interval_s = min_interval_s
        self.retries = retries
        self.backoff_s = backoff_s
        self.timeout_s = timeout_s
        self._sleep = sleep
        self._now = now
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, tuple[float, urllib.robotparser.RobotFileParser | bool]] = {}

    # ---- public API -------------------------------------------------------
    def get_text(self, url: str, ttl_s: int | None = None, respect_robots: bool = True) -> str:
        body = self.get_bytes(url, ttl_s=ttl_s, respect_robots=respect_robots)
        assert body is not None
        return body.data.decode("utf-8", errors="replace")

    def get_bytes(
        self,
        url: str,
        max_bytes: int = 25 * 1024 * 1024,
        cache: bool = True,
        respect_robots: bool = True,
        validators: dict | None = None,
        ttl_s: int | None = None,
    ) -> Body | None:
        """Fetch a URL. Returns None only for a 304 when validators were supplied."""
        ttl = self.ttl_s if ttl_s is None else ttl_s
        if cache:
            cached = self._cache_read(url, ttl)
            if cached == "404":
                raise NotFoundError(url)
            if cached is not None:
                return cached
        if respect_robots and not self._robots_allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if validators:
            if validators.get("etag"):
                headers["If-None-Match"] = validators["etag"]
            if validators.get("last_modified"):
                headers["If-Modified-Since"] = validators["last_modified"]
        try:
            body = self._request(url, headers, max_bytes)
        except NotFoundError:
            if cache:
                self._cache_write(url, b"", {"status": 404})
            raise
        if body is not None and cache:
            self._cache_write(url, body.data, {"status": 200})
        return body

    # ---- internals --------------------------------------------------------
    def _throttle(self, host: str) -> None:
        wait = self._last_request.get(host, 0) + self.min_interval_s - self._now()
        if wait > 0:
            self._sleep(wait)
        self._last_request[host] = self._now()

    def _request(self, url: str, headers: dict, max_bytes: int) -> Body | None:
        host = urlsplit(url).netloc
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            self._throttle(host)
            try:
                resp = self.session.get(url, headers=headers, timeout=self.timeout_s, stream=True)
            except requests.RequestException as error:
                last_error = error
            else:
                status = resp.status_code
                if status == 304:
                    return None
                if status == 404:
                    raise NotFoundError(url)
                if status == 429 or status >= 500:
                    last_error = HttpError(f"HTTP {status} for {url}")
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        self._sleep(min(int(retry_after), 60))
                elif status >= 400:
                    raise HttpError(f"HTTP {status} for {url}")
                else:
                    chunks, size = [], 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        size += len(chunk)
                        if size > max_bytes:
                            raise HttpError(f"response exceeds {max_bytes} bytes: {url}")
                        chunks.append(chunk)
                    validators = {
                        "etag": resp.headers.get("ETag"),
                        "last_modified": resp.headers.get("Last-Modified"),
                    }
                    return Body(b"".join(chunks), {k: v for k, v in validators.items() if v})
            if attempt < self.retries:
                delay = self.backoff_s * (2**attempt)
                log.info("retrying", extra={"url": url, "attempt": attempt + 1, "delay_s": delay})
                self._sleep(delay)
        raise HttpError(f"giving up on {url}: {last_error}")

    def _robots_allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots.get(origin)
        if cached and self._now() - cached[0] < 24 * 3600:
            verdict = cached[1]
        else:
            verdict = self._fetch_robots(origin)
            self._robots[origin] = (self._now(), verdict)
        if isinstance(verdict, bool):
            return verdict
        return verdict.can_fetch(self.user_agent, url)

    def _fetch_robots(self, origin: str):
        try:
            body = self._request(f"{origin}/robots.txt", {"User-Agent": self.user_agent}, 512 * 1024)
        except NotFoundError:
            return True  # no robots.txt: everything allowed
        except HttpError as error:
            if "HTTP 4" in str(error):
                return True
            log.warning("robots.txt unreachable; refusing to scrape", extra={"origin": origin})
            return False
        parser = urllib.robotparser.RobotFileParser()
        parser.parse((body.data.decode("utf-8", errors="replace") if body else "").splitlines())
        return parser

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        digest = hashlib.sha1(url.encode()).hexdigest()
        return self.cache_dir / f"{digest}.bin", self.cache_dir / f"{digest}.json"

    def _cache_read(self, url: str, ttl: int):
        data_path, meta_path = self._cache_paths(url)
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            return None
        age = self._now() - meta.get("fetched_at", 0)
        if meta.get("status") == 404:
            return "404" if age < self.negative_ttl_s else None
        if age >= ttl:
            return None
        try:
            return Body(data_path.read_bytes())
        except OSError:
            return None

    def _cache_write(self, url: str, data: bytes, meta: dict) -> None:
        data_path, meta_path = self._cache_paths(url)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        for path, payload in ((data_path, data), (meta_path, json.dumps({**meta, "fetched_at": self._now(), "url": url}).encode())):
            fd, tmp = tempfile.mkstemp(dir=self.cache_dir, suffix=".tmp")
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
            os.replace(tmp, path)
