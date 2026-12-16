"""Test doubles. No network anywhere in the suite."""

from __future__ import annotations

import io

from PIL import Image

from bingobot.scraping.http import Body, NotFoundError

from helpers import fake_sprite


class StubHttp:
    """Stands in for HttpClient. pages: url -> str | bytes | Exception."""

    def __init__(self, pages: dict | None = None) -> None:
        self.pages = pages or {}
        self.calls: list[str] = []

    def _lookup(self, url: str):
        self.calls.append(url)
        if url not in self.pages:
            raise NotFoundError(url)
        value = self.pages[url]
        if isinstance(value, Exception):
            raise value
        return value

    def get_text(self, url: str, **_kw) -> str:
        value = self._lookup(url)
        return value if isinstance(value, str) else value.decode()

    def get_bytes(self, url: str, **_kw):
        value = self._lookup(url)
        if value is None:
            return None
        data = value.encode() if isinstance(value, str) else value
        return Body(data, {"etag": "abc"})


class StubIcons:
    def __init__(self, hero=None, shiny_missing=False) -> None:
        self.shiny_missing = shiny_missing
        self.requests: list[tuple[str, str, bool]] = []
        self.type_requests: list = []
        self.hero, self.hero_requests = hero, []

    def fetch_image(self, url):
        self.hero_requests.append(url)
        return self.hero

    def type_icon(self, base_url, type_ref):
        from bingobot.imaging.icons import type_icon
        self.type_requests.append(type_ref)
        return type_icon(type_ref)

    def get(self, base_url, ref, shiny=False):
        self.requests.append((base_url, ref.name, shiny))
        image = fake_sprite(shiny=shiny and not self.shiny_missing)
        if shiny and self.shiny_missing:
            image.info["uicons_exact"] = False  # the repo had no shiny: the standard icon was used
        return image

    def inspect(self, base_url):
        from bingobot.imaging.icons import RepoReport
        return RepoReport(True, 1000, 900, True, 18, False)


def png_bytes(size=(64, 64)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, (10, 20, 30, 255)).save(out, "PNG")
    return out.getvalue()
