"""Turn Pokémon GO screenshots into structured facts.

Two screens matter:
  * the Pokémon's own page (optionally with the team leader's appraisal open): CP, species hints, size tag, gender, caught date
  * the Pokémon list ("group image"): each cell's CP and whether it has the blue "caught today" glow

Layout is found by anchoring on the game's own labels (WEIGHT/HEIGHT, "caught on", SHOW EVOLUTIONARY LINE) and scaling by the
screenshot width, so different phones work. Nothing here decides anything; judge.py does that, conservatively.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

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
    date_order: str | None = None  # "dmy" / "mdy" when the screenshot itself settles it (a day above 12); None = still ambiguous
    tag: str | None = None  # XXL / XXS / XL / XS when a size badge is visible
    tag_checked: bool = False  # False: couldn't find the height value, so absence of a tag means nothing
    tag_record: bool = False  # the pill is the gold "personal record" style (TALLEST / SHORTEST) instead of the usual teal
    gender: str | None = None  # None = unknown


@dataclass
class GroupCell:
    row: int
    col: int
    cp: int | None
    cp_confident: bool
    glow: bool  # the pale cyan "caught today" halo; only ever a bonus signal (never counted on a shiny, whose sprite is cyan too)
    shiny: bool = False  # the sparkle icon under the CP
    name: str | None = None  # the text under the sprite: the species unless the player renamed it (so it is only ever a hint)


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


DIGIT_H = 0.058  # height of the big CP digits as a share of the screenshot width (the same on every iPhone measured)
_CP_THRESHOLDS = (240, 230, 220)  # 'every channel at least this bright' counts as the CP's white text


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """8-connected blobs of a boolean mask as (x0, y0, x1, y1, pixel_count). Plain numpy/Python so no extra dependency is needed."""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    out = []
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        queue = deque([(y, x)])
        seen[y, x] = True
        x0 = x1 = x
        y0 = y1 = y
        count = 0
        while queue:
            cy, cx = queue.popleft()
            count += 1
            x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        queue.append((ny, nx))
        out.append((x0, y0, x1, y1, count))
    return out


def _cp_digit_mask(image: Image.Image, threshold: int) -> np.ndarray | None:
    """A tight black-and-white mask of just the big CP digits. The CP is pure white text, so a 'every channel is high' mask isolates
    it from yellow, teal or purple artwork (a grayscale threshold cannot). The digits are picked out by their size, which scales with
    the screenshot width, so the small 'CP' label, sparkles, arcs and the white corner circle are all ignored."""
    W, H = image.size
    box = (int(W * 0.36), int(H * 0.035), int(W * 0.64), int(H * 0.14))
    mask = np.asarray(image.crop(box)).astype(int).min(axis=2) >= threshold
    h0 = DIGIT_H * W
    blobs = [c for c in _components(mask) if 0.8 * h0 <= c[3] - c[1] + 1 <= 1.25 * h0 and c[4] > 0.04 * h0 * h0]
    if not blobs:
        return None
    reference = max(blobs, key=lambda c: c[3] - c[1])
    centre = (reference[1] + reference[3]) / 2
    row = sorted((c for c in blobs if abs((c[1] + c[3]) / 2 - centre) < 0.3 * h0), key=lambda c: c[0])
    run = [row[0]]
    for blob in row[1:]:
        if blob[0] - run[-1][2] < 0.6 * h0:  # neighbouring digits sit close together
            run.append(blob)
        else:
            break
    x0, x1 = min(c[0] for c in run), max(c[2] for c in run)
    lo, hi = int(max(0, centre - 0.62 * h0)), int(min(mask.shape[0], centre + 0.62 * h0))
    keep = np.zeros_like(mask)
    keep[lo:hi, x0 : x1 + 1] = mask[lo:hi, x0 : x1 + 1]  # includes any stray fragment of a digit (e.g. the bar of a 5)
    ys, xs = np.nonzero(keep)
    if ys.size == 0:
        return None
    pad = max(4, int(0.15 * (ys.max() - ys.min())))
    return keep[max(0, ys.min() - pad) : ys.max() + 1 + pad, max(0, xs.min() - pad) : xs.max() + 1 + pad]


def _glyph_masks(mask: np.ndarray) -> list[np.ndarray]:
    """Split a digit mask into one tight mask per digit. Columns with no ink separate digits; a digit whose pieces are stacked (the bar
    of a 5 sometimes separates from its body) stays together because they share columns."""
    columns = mask.any(axis=0)
    spans, start = [], None
    for x, inked in enumerate(columns):
        if inked and start is None:
            start = x
        elif not inked and start is not None:
            spans.append((start, x - 1))
            start = None
    if start is not None:
        spans.append((start, len(columns) - 1))
    glyphs = []
    for x0, x1 in spans:
        part = mask[:, x0 : x1 + 1]
        rows = np.nonzero(part.any(axis=1))[0]
        glyphs.append(part[rows.min() : rows.max() + 1])
    return glyphs


def _read_glyph(glyph: np.ndarray, ocr: OcrEngine, sizes: tuple[int, ...]) -> Counter:
    """Votes for one digit: each size, with and without thickened strokes, read as a single character."""
    ink = Image.fromarray(np.where(glyph, 0, 255).astype("uint8"))
    votes: Counter = Counter()
    for size in sizes:
        for thicken in (False, True):
            sized = ink.resize((max(1, int(ink.width * size / ink.height)), size), Image.LANCZOS)
            if thicken:
                sized = sized.filter(ImageFilter.MinFilter(3))
            text = ocr.text(ImageOps.expand(sized, border=28, fill=255), psm=10, whitelist="0123456789").strip().replace(" ", "")
            if text[:1].isdigit():
                votes[text[0]] += 1
    return votes


def read_cp_page(image: Image.Image, ocr: OcrEngine) -> CpReading:
    """The CP on a Pokémon's own page, read one digit at a time. Reading the whole number as a line misreads this font at some sizes
    (a thin 5 comes back as 9, a 6 as 7, or a digit is invented), so each digit is read on its own at the sizes that work, across
    several white thresholds. Digits where the reads agree cost one round; only a digit with any disagreement gets extra votes.
    `confident` needs every digit to win clearly, so a doubtful number goes to the group-image cross-check / staff instead."""
    glyph_sets = []
    for threshold in _CP_THRESHOLDS:
        mask = _cp_digit_mask(image, threshold)
        if mask is not None and mask.shape[0] >= 12 and mask.shape[1] >= 8:
            glyph_sets.append(_glyph_masks(mask))
    if not glyph_sets:
        return CpReading()
    count = Counter(len(g) for g in glyph_sets).most_common(1)[0][0]
    glyph_sets = [g for g in glyph_sets if len(g) == count]  # thresholds must agree on how many digits there are
    if not 2 <= count <= 4:
        return CpReading()
    per_digit = []
    for i in range(count):
        votes: Counter = Counter()
        for glyphs in glyph_sets:
            votes.update(_read_glyph(glyphs[i], ocr, (50,)))
        if len(votes) != 1 or sum(votes.values()) < 2 * len(glyph_sets):  # any disagreement or blank read: gather more votes
            for glyphs in glyph_sets:
                votes.update(_read_glyph(glyphs[i], ocr, (40, 60)))
        ranked = votes.most_common(2)
        if not ranked:
            return CpReading()
        per_digit.append(ranked)
    reading = int("".join(r[0][0] for r in per_digit))
    candidates = [reading]
    for i, ranked in enumerate(per_digit):  # plausible alternatives: flip one doubtful digit to its runner-up
        if len(ranked) > 1 and ranked[1][1] * 3 >= ranked[0][1] and len(candidates) < 3:
            candidates.append(int("".join((ranked[1][0] if j == i else r[0][0]) for j, r in enumerate(per_digit))))
    confident = all(r[0][1] >= 3 and (len(r) == 1 or r[0][1] >= 2 * r[1][1]) for r in per_digit)
    return CpReading(candidates, {reading: min(r[0][1] for r in per_digit)}, confident)


def read_cp_cell(band: Image.Image, ocr: OcrEngine) -> CpReading:
    """The CP of one cell in the Pokémon list. The digits are dark teal on a pale background and are the tallest shapes in the band
    (the little 'CP' label is shorter), so pick them by height and read only those. This also copes with the label's edge being
    clipped into the crop, which the plain digits-only read could not."""
    a = np.asarray(band.convert("RGB")).astype(int)
    mask = a.max(axis=2) < 150
    blobs = [c for c in _components(mask) if c[4] > 12]
    if not blobs:
        return CpReading()
    tallest = max(c[3] - c[1] + 1 for c in blobs)
    digits = sorted((c for c in blobs if c[3] - c[1] + 1 >= 0.8 * tallest), key=lambda c: c[0])
    run = [digits[0]]
    for blob in digits[1:]:
        if blob[0] - run[-1][2] < 0.8 * tallest:
            run.append(blob)
        else:
            break
    x0, x1 = min(c[0] for c in run), max(c[2] for c in run)
    y0, y1 = min(c[1] for c in run), max(c[3] for c in run)
    keep = mask[max(0, y0 - 2) : y1 + 3, x0 : x1 + 1]
    ink = Image.fromarray(np.where(keep, 0, 255).astype("uint8"))
    votes: Counter[int] = Counter()
    for target in (40, 60):
        for thicken in (False, True):
            sized = ink.resize((max(1, int(ink.width * target / ink.height)), target), Image.LANCZOS)
            if thicken:
                sized = sized.filter(ImageFilter.MinFilter(3))
            text = ocr.text(ImageOps.expand(sized, border=24, fill=255), psm=7, whitelist="0123456789").replace(" ", "")
            found = re.findall(r"\d{2,4}", text)
            if found:
                votes[int(found[-1])] += 1
    ordered = [cp for cp, _ in votes.most_common()]
    confident = bool(ordered) and votes[ordered[0]] >= 3 and (len(ordered) == 1 or votes[ordered[0]] >= 2 * votes[ordered[1]])
    if confident:
        return CpReading(ordered, dict(votes), True)
    # The quick whole-number read wasn't clear-cut (this font can turn a 5 into a 9), so read the digits one at a time instead.
    glyphs = _glyph_masks(keep)
    if 2 <= len(glyphs) <= 4:
        per_digit = []
        for glyph in glyphs:
            digit_votes = _read_glyph(glyph, ocr, (50,))
            if len(digit_votes) != 1 or sum(digit_votes.values()) < 2:
                digit_votes.update(_read_glyph(glyph, ocr, (40, 60)))
            if not digit_votes:
                break
            per_digit.append(digit_votes.most_common(2))
        else:
            reading = int("".join(r[0][0] for r in per_digit))
            clear = all(r[0][1] >= 2 and (len(r) == 1 or r[0][1] >= 2 * r[1][1]) for r in per_digit)
            if clear or not ordered:
                return CpReading([reading] + [c for c in ordered if c != reading][:2], {reading: min(r[0][1] for r in per_digit)}, clear)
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


def detect_gender(image: Image.Image, threshold: float = 0.7, margin: float = 0.08) -> str | None:
    """Template-match the male / female icon beside the HP bar. Returns ♂ / ♀, or None when neither is clearly there.

    None does NOT mean 'genderless' on its own: Pokémon with no gender (Klink, Magnemite...) simply show no icon, so the judge
    combines this with what the species can be. The search area is placed by screenshot *width*, because the icon sits at the same
    width-relative position on every phone while its height-relative position moves with the screen's aspect ratio."""
    W = image.width
    s = _scale(image)
    gray = np.array(ImageOps.grayscale(image))
    region = (int(W * 0.80), int(W * 0.90), int(W * 0.97), min(image.height, int(W * 1.07)))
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
    ranked = sorted(scores.values(), reverse=True)
    best = max(scores, key=scores.get)
    if scores[best] < threshold or (len(ranked) > 1 and ranked[0] - ranked[1] < margin):
        return None
    return best


def _badge_pixels(image: Image.Image, height_word: Word) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The area around the top of the height value, and masks of its gold and teal pixels. The size pill is teal normally (dimmed to a
    grey-teal when the appraisal overlay is open) and gold when it is a personal record (the game also prints TALLEST / SHORTEST in gold
    under the height then). They are told apart from the pink-red page background by hue: the background's red channel is above its
    green/blue, the pill's is below. Wide blue pills (Great, Ultra, Remote Trade) are filtered later by shape, and teal needs blue ~ green."""
    s = _scale(image)
    box = (int(max(0, height_word.left - 10 * s)), int(max(0, height_word.top - 115 * s)), int(height_word.right + 60 * s), int(height_word.top + 16 * s))  # the pill's tail dips into the height value's box
    a = np.asarray(image.crop(box).convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    brightest = a.max(axis=2)
    gold = (r - b > 60) & (g - b > 30) & (r >= g - 10) & (brightest > 140)
    teal = (g - r > 10) & (b - r > 5) & (abs(b - g) <= 22) & (brightest > 115) & (brightest <= 218) & (brightest - a.min(axis=2) >= 12)  # the white letters (brighter than any pill) aren't pill
    cutoff = int((115 + 8) * s)  # the pill's round body sits above the height value; below this line are only the digits' soft edges
    gold[cutoff:] = False
    teal[cutoff:] = False
    return a, gold, teal


def _pill_blob(mask: np.ndarray, width: int, s: float) -> tuple[np.ndarray | None, bool]:
    """The size pill among the coloured blobs: a compact, roughly round bubble about 3-9% of the screen width across. Returns
    (pill_mask, ambiguous). `ambiguous` means something pill-coloured and sizeable was there but wasn't a whole pill (for example partly
    hidden behind the Team Leader), which must NOT be read as 'no badge'."""
    blobs = [c for c in _components(mask) if c[4] >= 250 * s * s]
    best = None
    for x0, y0, x1, y1, count in sorted(blobs, key=lambda c: -c[4]):
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if 0.03 * width <= w <= 0.09 * width and 0.03 * width <= h <= 0.08 * width and 0.7 <= w / h <= 1.8:
            best = (x0, y0, x1, y1)
            break
    if best is None:
        return None, bool(blobs)
    x0, y0, x1, y1 = best
    pill = np.zeros_like(mask)
    pill[y0 : y1 + 1, x0 : x1 + 1] = mask[y0 : y1 + 1, x0 : x1 + 1]
    return pill, False


def _largest_blob(mask: np.ndarray) -> np.ndarray:
    """A boolean mask holding only the biggest 8-connected blob of `mask` (the size pill, not stray coloured edge pixels)."""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    best: list[tuple[int, int]] = []
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        queue, members = deque([(y, x)]), []
        seen[y, x] = True
        while queue:
            cy, cx = queue.popleft()
            members.append((cy, cx))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        queue.append((ny, nx))
        if len(members) > len(best):
            best = members
    out = np.zeros_like(mask, dtype=bool)
    for y, x in best:
        out[y, x] = True
    return out


def _pill_letters(a: np.ndarray, pill: np.ndarray) -> np.ndarray:
    """The letter pixels of the size pill: those clearly brighter than this pill's own colour (so it works for a normal, dimmed or gold
    pill alike), on the pill's round body only (not its tail, and not the height digits it can touch) and between its left and right
    edges on each row, so page-white around the pill is never counted."""
    luminance = a.mean(axis=2)
    ink = luminance > np.median(luminance[pill]) + 35
    extent = np.zeros(pill.shape[0], dtype=int)  # left-to-right reach per row (letters leave holes, so counting pixels would undercount)
    for y in range(pill.shape[0]):
        xs = np.nonzero(pill[y])[0]
        if xs.size:
            extent[y] = xs.max() - xs.min() + 1
    widths = extent
    widest = int(widths.argmax())
    lo = hi = widest
    while lo > 0 and widths[lo - 1] >= 0.6 * widths[widest]:
        lo -= 1
    while hi < len(widths) - 1 and widths[hi + 1] >= 0.6 * widths[widest]:
        hi += 1
    inset = max(3, int(round(0.004 * a.shape[1])))  # stay clear of the pill's rim, where it blends into the white page
    letters = np.zeros_like(ink)
    for y in range(lo + inset, hi - inset + 1):
        xs = np.nonzero(pill[y])[0]
        if xs.size:
            letters[y, xs.min() + inset : xs.max() + 1 - inset] = ink[y, xs.min() + inset : xs.max() + 1 - inset]
    return letters


def _letter_features(glyph: np.ndarray) -> dict[str, float]:
    """Ink in a few regions of a letter squeezed onto a 24x24 grid: enough to tell the badge's three letters apart by shape."""
    small = np.asarray(Image.fromarray(glyph.astype("uint8") * 255).resize((24, 24), Image.BILINEAR)) > 100
    share = lambda ys, xs: float(small[ys, xs].mean())
    return {
        "centre": share(slice(9, 15), slice(9, 15)), "mid_left": share(slice(9, 15), slice(0, 5)), "mid_right": share(slice(9, 15), slice(19, 24)),
        "top_right": share(slice(0, 10), slice(12, 24)), "left_edge": float(small[3:21, :5].any(axis=1).mean()), "bottom_edge": float(small[19:, :].any(axis=0).mean()),
    }


def _is_x(f: dict[str, float]) -> bool:
    return f["centre"] >= 0.5 and f["mid_left"] <= 0.15 and f["mid_right"] <= 0.1  # the two strokes cross only in the middle: both sides are empty there


def _split_merged(glyphs: list[np.ndarray]) -> list[np.ndarray]:
    """Two letters that touch come out as one wide shape; cut it at its thinnest column near the middle."""
    out: list[np.ndarray] = []
    for g in glyphs:
        h, w = g.shape
        if w >= 1.5 * h:
            lo, hi = int(w * 0.35), int(w * 0.65) + 1
            cut = lo + int(np.argmin(g[:, lo:hi].sum(axis=0)))
            for part in (g[:, :cut], g[:, cut:]):
                rows = np.nonzero(part.any(axis=1))[0]
                if rows.size and part.shape[1] > 2:
                    out.append(part[rows.min() : rows.max() + 1])
        else:
            out.append(g)
    return out


def _is_l(f: dict[str, float]) -> bool:
    return f["left_edge"] >= 0.8 and f["bottom_edge"] >= 0.6 and f["top_right"] < 0.08 and f["centre"] <= 0.6


def read_tag(image: Image.Image, height_word: Word, ocr: OcrEngine) -> tuple[str | None, bool]:
    """The XXL / XXS (or XL / XS) pill above the height value: found by colour, its letters read from their shape.

    Returns (tag, trustworthy). No badge at all is a trustworthy "no tag". A badge whose letters can't be read cleanly is NOT
    trustworthy: the caller must treat it as unknown (staff review) instead of guessing between XL and XXL. The letters are split
    apart and judged one by one (a whole-word OCR read drops or merges the X's at this size): X and L are recognised by shape, and an S
    additionally needs the OCR to agree. Gold (personal record) and teal pills read the same."""
    s = _scale(image)
    a, gold, teal = _badge_pixels(image, height_word)
    pill, ambiguous = _pill_blob(gold | teal, image.width, s)
    if pill is None:
        return (None, False) if ambiguous else (None, True)  # a partly hidden pill is unknown; nothing pill-coloured at all is "no badge"
    white = _pill_letters(a, pill)
    if white.sum() < 60 * s * s:
        return None, False
    ys, xs = np.nonzero(white)
    glyphs = _glyph_masks(white[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1])
    tallest = max(g.shape[0] for g in glyphs)
    glyphs = _split_merged([g for g in glyphs if g.shape[0] >= 0.6 * tallest])  # specks from a letter's edge are not letters; touching letters are cut apart
    if len(glyphs) not in (2, 3):
        return None, False
    features = [_letter_features(g) for g in glyphs]
    if not all(_is_x(f) for f in features[:-1]):
        return None, False
    last = features[-1]
    if _is_l(last):
        return "X" * (len(glyphs) - 1) + "L", True
    if _is_x(last):
        return None, False
    votes: Counter[str] = Counter()
    ink = Image.fromarray(np.where(glyphs[-1], 0, 255).astype("uint8"))
    for size in (60, 90, 120):
        for thicken in (False, True):
            sized = ink.resize((max(1, int(ink.width * size / ink.height)), size), Image.LANCZOS)
            if thicken:
                sized = sized.filter(ImageFilter.MinFilter(3))
            text = ocr.text(ImageOps.expand(sized, border=30, fill=255), psm=10, whitelist="XLS").strip()
            if text[:1] in ("X", "L", "S"):
                votes[text[0]] += 1
    if votes.get("S", 0) >= 3 and votes["S"] > votes.get("X", 0) + votes.get("L", 0):
        return "X" * (len(glyphs) - 1) + "S", True
    return None, False


def badge_is_record(image: Image.Image, height_word: Word) -> bool:
    """True when the size pill is the gold 'personal record' style rather than the usual teal. Informational only: an XXL is an XXL
    either way, so this never changes whether a square matches."""
    s = _scale(image)
    _, gold, teal = _badge_pixels(image, height_word)
    pill, _ = _pill_blob(gold | teal, image.width, s)
    return bool(pill is not None and (pill & gold).sum() > (pill & teal).sum())


def _candy_species(words: list[Word], candy: Word, scale: float) -> str | None:
    """The species named just before a 'CANDY' label (e.g. 'MANKEY CANDY')."""
    before = [p for p in words if abs(p.top - candy.top) < 14 * max(1.0, scale) and p.right <= candy.left + 4 and p.left > candy.left - 330 * scale]
    before.sort(key=lambda p: p.left)
    text = " ".join(p.text for p in before if p.text.upper() != "CANDY")
    return normalise_name(text) if text else None


# ---- the Pokémon's own page ---------------------------------------------------------------------
def parse_appraisal(image: Image.Image, ocr: OcrEngine) -> Appraisal:
    image = image.convert("RGB")
    W, H = image.size
    out = Appraisal()
    words = ocr.words(image)

    # CP: the big number at the top
    out.cp = read_cp_page(image, ocr)
    if out.cp.best is None:  # fall back to the older fixed-crop read
        out.cp = read_cp(image.crop((int(W * 0.36), int(H * 0.045), int(W * 0.62), int(H * 0.125))), ocr)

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
            name = _candy_species(lines, w, _scale(image))
            if name:
                out.species_hints["candy"] = name
    name_words = [w for w in words if 0.40 * H < w.top < 0.435 * H and 0.2 * W < w.left < 0.8 * W and w.conf > 40]
    if name_words:
        out.species_hints["name"] = normalise_name(" ".join(w.text for w in sorted(name_words, key=lambda w: w.left)))

    # caught date (needs the appraisal overlay)
    for w in words:
        m = _DATE.search(w.text)
        if m and w.top > 0.7 * H:
            out.caught_raw = m.group(0)
            a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if a > 12 and b <= 12:
                out.date_order = "dmy"  # e.g. 13/12/2026 can only be day-first
            elif b > 12 and a <= 12:
                out.date_order = "mdy"
            for day, month in ((a, b), (b, a)):  # day-first and month-first are both common
                try:
                    d = date(year, month, day)
                except ValueError:
                    continue
                if d not in out.caught_on:
                    out.caught_on.append(d)

    # The whole-page pass sometimes misses the small candy line; with no reliable species line yet, look at just that band.
    if "candy" not in out.species_hints and "caught_line" not in out.species_hints:
        top = int(H * 0.58)
        band = ocr.words(image.crop((0, top, W, int(H * 0.76))))
        for w in band:
            if w.text.upper() == "CANDY":
                name = _candy_species(band, w, _scale(image))
                if name:
                    out.species_hints["candy"] = name
                    break

    # size tag, anchored on the height value (right-hand stat)
    heights = [w for w in words if _HEIGHT.match(w.text) and w.left > 0.55 * W and 0.45 * H < w.top < 0.65 * H]
    if heights:
        out.tag, out.tag_checked = read_tag(image, heights[0], ocr)  # an unreliable read leaves tag_checked False
        out.tag_record = out.tag is not None and badge_is_record(image, heights[0])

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


GLOW_THRESHOLD = 0.04  # (the older share-of-cyan-pixels measure; kept for reference, no longer what decides)
GLOW_SCORE_MIN = 3.5  # the weakest real halo seen scores 5.0 (a dark Gastly); the strongest "no halo" cell scores 2.0


def glow_score(image: Image.Image, x: int, top: int, s: float) -> float:
    """How strongly a soft pale-cyan halo surrounds a cell's sprite, as the extra cyan tint in the rings 25-90 px out from the sprite's
    centre compared with the plain page further out. The halo is a soft blob behind the Pokémon, so this works for dark and solid
    sprites that hide the inner part of it, and for pale sprites, where counting cyan pixels did not. About 0 with no halo; 5-30 with one."""
    x0, y0 = int((x - 60) * s), int(top)
    crop = image.crop((x0, y0, int((x + 280) * s), min(image.height, int(top + 330 * s)))).convert("RGB")
    a = np.asarray(crop).astype(float)
    if a.size == 0:
        return 0.0
    tint = (a[..., 1] + a[..., 2]) / 2 - a[..., 0]
    yy, xx = np.mgrid[0 : tint.shape[0], 0 : tint.shape[1]]
    d = np.hypot(xx + x0 - (x + 110) * s, yy + y0 - (top + 165 * s)) / s
    far = (d > 150) & (d < 200)
    if far.sum() < 200:  # the cell is cut off by the screen edge: not enough plain page to compare with
        return 0.0
    baseline = float(np.median(tint[far]))
    rings = [(lo, hi) for lo, hi in ((25, 45), (45, 65), (65, 90))]
    scores = [float(np.median(tint[(d >= lo) & (d < hi)])) - baseline for lo, hi in rings if ((d >= lo) & (d < hi)).sum() >= 100]
    return max(scores) if scores else 0.0


def is_shiny_cell(image: Image.Image, x: int, top: int, s: float) -> bool:
    """The dark-teal sparkle icon the list draws under a shiny Pokémon's CP (about 9-10% of this box, under 0.3% otherwise)."""
    box = (int((x - 30) * s), int(top + 68 * s), int((x + 75) * s), int(top + 125 * s))
    a = np.asarray(image.crop(box).convert("RGB")).astype(int)
    if a.size == 0:
        return False
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return float(((b - r > 25) & (r < 110) & (g < 140) & (b > 70)).mean()) > 0.03


def _cell_name(image: Image.Image, x: int, top: int, s: float, ocr: OcrEngine) -> str | None:
    """The name printed under a cell's sprite (a nickname if the player set one). Icons beside it (tag, Lucky) and stray marks are dropped."""
    y0, y1 = int(top + 275 * s), int(top + 370 * s)
    if y0 >= image.height - 12:
        return None
    band = image.crop((int((x - 40) * s), y0, int((x + 260) * s), min(image.height, y1)))
    text = re.sub(r"[^\w \-'.:]", " ", ocr.text(band, psm=7), flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip(" _-.:")
    return text or None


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
            cell_band = image.crop((x0, int(top - 6 * s), int(x0 + 141 * s), int(top + 62 * s)))
            reading = read_cp_cell(cell_band, ocr)
            if reading.best is None:
                reading = read_cp(cell_band, ocr)  # the older digits-only read as a fallback
            if reading.best is None:
                continue
            sprite_box = (int((135 + 381 * col - 25) * s), int(top + 60 * s), int((135 + 381 * col + 245) * s), int(top + 270 * s))
            shiny = is_shiny_cell(image, int(135 + 381 * col), top, s)
            name = _cell_name(image, int(135 + 381 * col), top, s, ocr)
            found.append(GroupCell(row, col, reading.best, reading.confident, (not shiny) and glow_score(image, int(135 + 381 * col), top, s) >= GLOW_SCORE_MIN, shiny, name))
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

    def kind(self, image: Image.Image) -> str:
        """'group' for the Pokémon list (its search bar has the 'Show evolutionary line' toggle under it), otherwise 'pokemon'.
        Players can send either with the one submit command, so the bot works out which it was given."""
        W, H = image.size
        for word in self.ocr.words(image.crop((0, int(H * 0.15), W, int(H * 0.30)))):
            if word.text.upper().startswith("EVOLUTION"):
                return "group"
        return "pokemon"
