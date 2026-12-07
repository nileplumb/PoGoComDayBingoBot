"""OCR behind a small interface so the rest of the code (and the tests) don't depend on Tesseract.

Screenshots are only ever handled in memory. Tesseract needs temp files, which pytesseract creates and removes itself;
`sweep_temp` clears anything a crash might have left behind.
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageOps

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


class OcrEngine(Protocol):
    def words(self, image: Image.Image) -> list[Word]: ...

    def text(self, image: Image.Image, psm: int = 7, whitelist: str | None = None) -> str: ...


def tesseract_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


class TesseractOcr:
    def __init__(self, timeout_s: int = 30) -> None:
        import pytesseract

        self._pt = pytesseract
        self.timeout_s = timeout_s

    def words(self, image: Image.Image) -> list[Word]:
        data = self._pt.image_to_data(
            ImageOps.grayscale(image), config="--psm 11", output_type=self._pt.Output.DICT, timeout=self.timeout_s
        )
        out = []
        for i, text in enumerate(data["text"]):
            text = text.strip()
            if text and float(data["conf"][i]) > 0:
                out.append(Word(text, data["left"][i], data["top"][i], data["width"][i], data["height"][i], float(data["conf"][i])))
        return out

    def text(self, image: Image.Image, psm: int = 7, whitelist: str | None = None) -> str:
        config = f"--psm {psm}" + (f" -c tessedit_char_whitelist={whitelist}" if whitelist else "")
        return self._pt.image_to_string(image, config=config, timeout=self.timeout_s).strip()


def sweep_temp(directory: Path, max_age_s: int = 600) -> int:
    """Delete stray files older than max_age_s from the screenshot/OCR temp folder. Returns how many were removed."""
    removed = 0
    if not directory.is_dir():
        return 0
    cutoff = time.time() - max_age_s
    for path in directory.iterdir():
        try:
            if path.stat().st_mtime < cutoff:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
                removed += 1
        except OSError as error:
            log.warning("temp sweep failed", extra={"path": str(path), "error": str(error)})
    return removed
