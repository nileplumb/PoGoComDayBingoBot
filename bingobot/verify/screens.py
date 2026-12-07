"""Turn Pokémon GO screenshots into structured facts.

Two screens matter:
  * the Pokémon's own page (optionally with the team leader's appraisal open): CP, species hints, size tag, gender, caught date
  * the Pokémon list ("group image"): each cell's CP and whether it has the blue "caught today" glow

Layout is found by anchoring on the game's own labels (WEIGHT/HEIGHT, "caught on", SHOW EVOLUTIONARY LINE) and scaling by the
screenshot width, so different phones work. Nothing here decides anything; judge.py does that, conservatively.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .ocr import OcrEngine, Word

REF_W = 1206  # the width the layout numbers below were measured at
TEMPLATES = Path(__file__).parent / "templates"
MALE, FEMALE = "\u2642", "\u2640"
_NUM = re.compile(r"\d{2,4}")
_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")
_HEIGHT = re.compile(r"^\d+(\.\d+)?m$")


# ---- results ------------------------------------------------------------------------------------
@dataclass
class CpReading:
    candidates: list[int] = field(default_factory=list)  # most-voted first
    votes: dict[int, int] = field(default_factory=dict)
    confident: bool = False

    @property
    def best(self) -> int | None:
        return self.candidates[0] if self.candidates else None


@dataclass
class Appraisal:
    cp: CpReading = field(default_factory=CpReading)
    species_hints: dict[str, str] = field(default_factory=dict)  # source -> UPPER_SNAKE name (caught_line / candy / name)
    caught_on: list[date] = field(default_factory=list)  # possible readings (day/month order is ambiguous)
    caught_raw: str | None = None
    tag: str | None = None  # XXL / XXS / XL / XS when a size badge is visible
    tag_checked: bool = False  # False: couldn't find the height value, so absence of a tag means nothing
    gender: str | None = None  # None = unknown


@dataclass
class GroupCell:
    row: int
    col: int
    cp: int | None
    cp_confident: bool
    glow: bool


@dataclass
class GroupScreen:
    cells: list[GroupCell] = field(default_factory=list)

    def with_cp(self, cp: int) -> list[GroupCell]:
        return [c for c in self.cells if c.cp == cp]


# ---- helpers ------------------------------------------------------------------------------------
def normalise_name(text: str) -> str:
    text = re.sub(r"[’']", "", text)
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()


def _scale(image: Image.Image) -> float:
    return image.width / REF_W


def read_cp(band: Image.Image, ocr: OcrEngine) -> CpReading:
    """Vote across four preprocessing variants of a digits-only crop. Overlapping artwork can fool some variants, so a
    reading that is not `confident` must be treated as 'one of these numbers', never as fact."""
    gray = ImageOps.grayscale(band)
    big = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)  # (3x misreads some 5s; 2x was best on samples)
    hi = big.point(lambda v: 255 if v > 200 else 0)
    votes: Counter[int] = Counter()
    for variant in (big, ImageOps.invert(big), hi, ImageOps.invert(hi)):
        text = ocr.text(variant, psm=7, whitelist="0123456789")
        found = _NUM.findall(text.replace(" ", ""))
        if found:
            votes[int(found[-1])] += 1
    ordered = [cp for cp, _ in votes.most_common()]
    confident = bool(ordered) and votes[ordered[0]] >= 2 and (len(ordered) == 1 or votes[ordered[0]] >= 3 * votes[ordered[1]])
    return CpReading(ordered, dict(votes), confident)


def _find_template(image_gray: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int]) -> float:
    """Best normalised cross-correlation of the template inside region (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = region
    area = image_gray[y0:y1, x0:x1].astype(np.float32)
    th, tw = template.shape
    if area.shape[0] < th or area.shape[1] < tw:
        return 0.0
    t = template.astype(np.float32)
    t = (t - t.mean()) / (t.std() + 1e-6)
    best = -1.0
    step = max(1, tw // 20)
    for y in range(0, area.shape[0] - th + 1, step):
        for x in range(0, area.shape[1] - tw + 1, step):
            patch = area[y : y + th, x : x + tw]
            p = (patch - patch.mean()) / (patch.std() + 1e-6)
            best = max(best, float((p * t).mean()))
    return best


def detect_gender(image: Image.Image, threshold: float = 0.7) -> str | None:
    """Template-match the gender icon next to the Pokémon's name. Only icons we have a template for can be recognised
    (currently male); anything else is reported as unknown rather than guessed."""
    s = _scale(image)
    gray = np.array(ImageOps.grayscale(image))
    region = (int(image.width * 0.78), int(image.height * 0.41), int(image.width * 0.97), int(image.height * 0.50))
    scores = {}
    for symbol, name in ((MALE, "male"), (FEMALE, "female")):
        path = TEMPLATES / f"{name}.png"
        if not path.exists():
            continue
        with Image.open(path) as tpl:
            tpl = ImageOps.grayscale(tpl)
            tpl = tpl.resize((max(8, int(tpl.width * s)), max(8, int(tpl.height * s))), Image.LANCZOS)
        scores[symbol] = _find_template(gray, np.array(tpl), region)
    if not scores:
        return None
    best = max(scores, key=scores.get)
    return best if scores[best] >= threshold else None


def read_tag(image: Image.Image, height_word: Word, ocr: OcrEngine) -> tuple[str | None, bool]:
    """The XXL / XXS (or XL / XS) pill above the height value: found by colour, read from its white letters.

    Returns (tag, trustworthy). No badge at all is a trustworthy "no tag". A badge whose letters the OCR reads inconsistently
    is NOT trustworthy: the caller must treat it as unknown (staff review) instead of guessing between XL and XXL."""
    s = _scale(image)
    x0, y0 = int(height_word.left + 40 * s), int(height_word.top - 100 * s)
    region = image.crop((x0, max(0, y0), int(height_word.right + 40 * s), int(height_word.top - 15 * s)))
    a = np.asarray(region.convert("RGB")).astype(int)
    vivid = ((a.max(axis=2) - a.min(axis=2)) > 70) & (a.max(axis=2) > 150)
    if vivid.sum() < 600 * s * s:
        return None, True  # no badge
    ys, xs = np.where(vivid)
    pill = a[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    white = pill.min(axis=2) > 200
    if white.sum() < 80 * s * s:
        return None, False
    letters = Image.fromarray((255 - white.astype("uint8") * 255))
    votes: Counter[str] = Counter()
    for target in (70, 100, 130, 160):  # several sizes: single-line mode (psm 7) is reliable, but the letter size matters
        factor = target / max(1, letters.height)
        sized = ImageOps.expand(letters.resize((max(1, int(letters.width * factor)), target), Image.LANCZOS), border=20, fill=255)
        text = ocr.text(sized, psm=7, whitelist="XLS")
        if text in ("XXL", "XXS", "XL", "XS"):
            votes[text] += 1
    if votes:
        (text, count), *rest = votes.most_common()
        if count >= 3 and all(count > other for _, other in rest):
            return text, True
    return None, False


# ---- the Pokémon's own page ---------------------------------------------------------------------
def parse_appraisal(image: Image.Image, ocr: OcrEngine) -> Appraisal:
    image = image.convert("RGB")
    W, H = image.size
    out = Appraisal()
    words = ocr.words(image)

    # CP: the big number at the top
    out.cp = read_cp(image.crop((int(W * 0.36), int(H * 0.045), int(W * 0.75), int(H * 0.105))), ocr)  # digits only, not the "CP" label

    # species hints
    lines = [w for w in words]
    for i, w in enumerate(lines):
        if w.text.lower() == "this":
            tail = lines[i + 1 : i + 6]
            names = []
            for t in tail:
                if t.text.lower() == "was":
                    break
                names.append(t.text)
            if names and any(t.text.lower() == "was" for t in tail):
                out.species_hints["caught_line"] = normalise_name(" ".join(names))
        if w.text.upper() == "CANDY" and "candy" not in out.species_hints:
            before = [p for p in lines if abs(p.top - w.top) < 14 and p.right <= w.left + 4 and p.left > w.left - 330 * _scale(image)]
            before.sort(key=lambda p: p.left)
            if before:
                out.species_hints["candy"] = normalise_name(" ".join(p.text for p in before if p.text.upper() != "CANDY"))
    name_words = [w for w in words if 0.40 * H < w.top < 0.435 * H and 0.2 * W < w.left < 0.8 * W and w.conf > 40]
    if name_words:
        out.species_hints["name"] = normalise_name(" ".join(w.text for w in sorted(name_words, key=lambda w: w.left)))

    # caught date (needs the appraisal overlay)
    for w in words:
        m = _DATE.search(w.text)
        if m and w.top > 0.7 * H:
            out.caught_raw = m.group(0)
            a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
            for day, month in ((a, b), (b, a)):  # day-first and month-first are both common
                try:
                    d = date(year, month, day)
                except ValueError:
                    continue
                if d not in out.caught_on:
                    out.caught_on.append(d)

    # size tag, anchored on the height value (right-hand stat)
    heights = [w for w in words if _HEIGHT.match(w.text) and w.left > 0.55 * W and 0.45 * H < w.top < 0.65 * H]
    if heights:
        out.tag, out.tag_checked = read_tag(image, heights[0], ocr)  # an unreliable read leaves tag_checked False

    out.gender = detect_gender(image)
    return out


# ---- the Pokémon list ("group image") -----------------------------------------------------------
def glow_fraction(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    """Share of the region that is the pale cyan halo the game draws behind Pokémon caught today."""
    a = np.asarray(image.crop(box).convert("RGB")).astype(int)
    if a.size == 0:
        return 0.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    cyan = (b > r + 28) & (g > r + 18) & (b > 150)
    return float(cyan.mean())


GLOW_THRESHOLD = 0.04


def parse_group(image: Image.Image, ocr: OcrEngine, max_rows: int = 6) -> GroupScreen:
    image = image.convert("RGB")
    W, H = image.size
    s = _scale(image)
    anchor = next((w for w in ocr.words(image.crop((0, int(H * 0.15), W, int(H * 0.30)))) if w.text.upper().startswith("EVOLUTION")), None)
    anchor_y = (int(H * 0.15) + anchor.top) if anchor else int(0.2296 * H)
    screen = GroupScreen()
    for row in range(max_rows):
        top = int(anchor_y + (85 + 436 * row) * s)
        if top + 62 * s > H * 0.95:
            break
        found = []
        for col in range(3):
            x0 = int((135 + 381 * col + 40) * s)  # just the big digits, not the small "CP" label
            reading = read_cp(image.crop((x0, int(top - 6 * s), int(x0 + 141 * s), int(top + 62 * s))), ocr)
            if reading.best is None:
                continue
            sprite_box = (int((135 + 381 * col - 25) * s), int(top + 60 * s), int((135 + 381 * col + 245) * s), int(top + 270 * s))
            found.append(GroupCell(row, col, reading.best, reading.confident, glow_fraction(image, sprite_box) >= GLOW_THRESHOLD))
        if not found:
            break  # first empty row: the list has ended
        screen.cells.extend(found)
    return screen


class ScreenReader:
    """The one object the service talks to. Without an OCR engine (Tesseract not installed) `available` is False."""

    def __init__(self, ocr: OcrEngine | None) -> None:
        self.ocr = ocr

    @property
    def available(self) -> bool:
        return self.ocr is not None

    def appraisal(self, image: Image.Image) -> Appraisal:
        return parse_appraisal(image, self.ocr)

    def group(self, image: Image.Image) -> GroupScreen:
        return parse_group(image, self.ocr)
