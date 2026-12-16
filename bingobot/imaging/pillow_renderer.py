"""Pillow renderer.

monthly   : logo + header sprites over the news post's artwork (or a colour gradient), a 3x3 grid tinted from the
            featured Pokémon's colours. Extended mode adds the CP table section underneath.
year_end  : logo + Day 1 / Day 2 sprite clusters and a 3x4 grid with one outlined Pokémon per square.
All text is Lato (the gender symbols fall back to DejaVu: Lato has no glyph for them).
"""

from __future__ import annotations

import io
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from ..cards import Card
from .base import RGB, RenderAssets
from .colours import DEFAULT_COLOURS, dominant_colour, shade  # noqa: F401

ASSETS = Path(__file__).parent / "assets"
W = 514
HEADER_H = 144
ROUNDUP_STRIP_H = 142  # day pills, logo and sprite clusters, under the big header image on the year-end card
PILL_H = 22
CHIP_H = 34  # an attack chip under a header sprite (multi-Pokémon cards)
GRID_X = [14, 177, 339, 500]
GRID_Y = [144, 254, 365, 476]
PAD = 6  # bottom padding, matching the side margins
COMPACT_H = GRID_Y[-1] + PAD  # 482
EXTENDED_H = 816

# Extended section geometry (measured from the original design).
TABLE_TOP, ROW_H = 571, 23.9
COL_X0, COL_W, LABEL_W = [5, 131, 257, 383], 126, 44
HEADLINES = {15: 170, 20: 305, 25: 440}  # level -> x centre
# The bonus block is centred on the text of the "Lvl 35" cell: from its label to the end of its value.
LVL35_LEFT = COL_X0[3] + 4
LVL35_RIGHT = {False: COL_X0[3] + COL_W - 12, True: COL_X0[3] + COL_W - 3}  # single / dual: where the value text ends
BONUS_CENTRES = {dual: (LVL35_LEFT + right) // 2 for dual, right in LVL35_RIGHT.items()}  # 442 / 446
BONUS_MAX_W = 509 - COL_X0[3] - 8  # stay inside the table's right margin

HEADER_BOXES = ((6, 2, 176, 142), (338, 2, 508, 142))
GOLD = (255, 214, 64)
YEAR_END_COLOURS: list[RGB] = [(255, 205, 40), (50, 130, 235)]
PILL_COLOURS = ((226, 126, 170), (120, 190, 240))
TAGS = ("XXS", "XS", "XL", "XXL")


# ---- small helpers -----------------------------------------------------------------------------
@lru_cache(maxsize=64)
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / "fonts" / name), size)


def lato(size: int) -> ImageFont.FreeTypeFont:
    return _font("Lato-Regular.ttf", size)


def symbols(size: int) -> ImageFont.FreeTypeFont:
    return _font("DejaVuSansMono.ttf", size)


@lru_cache(maxsize=32)
def _asset(path: str) -> Image.Image:
    return Image.open(ASSETS / path).convert("RGBA")


MALE_SYMBOL, FEMALE_SYMBOL = "\u2642", "\u2640"


def gender_icon(symbol: str) -> Image.Image | None:
    """The supplied round blue/red gender icons (None for anything else)."""
    name = {MALE_SYMBOL: "male", FEMALE_SYMBOL: "female"}.get(symbol)
    return _asset(f"icons/{name}.png") if name else None


def is_tag(text: str) -> bool:
    return text in TAGS


def clue_fill(text: str):
    """Chase tags (XXL / XXS) are drawn in gold so they stand out."""
    return GOLD if text in ("XXL", "XXS") else "white"


def fit(image: Image.Image, width: int, height: int) -> Image.Image:
    ratio = min(width / image.width, height / image.height)
    return image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))), Image.LANCZOS)


def put(canvas: Image.Image, layer: Image.Image, xy: tuple[int, int]) -> None:
    """Alpha-composite that tolerates layers hanging off the canvas."""
    canvas.paste(layer, xy, layer)


def put_centered(canvas: Image.Image, layer: Image.Image, cx: float, cy: float) -> None:
    put(canvas, layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


def silhouette(image: Image.Image, opacity: float) -> Image.Image:
    alpha = image.getchannel("A").point(lambda a: int(a * opacity))
    out = Image.new("RGBA", image.size, (255, 255, 255, 255))
    out.putalpha(alpha)
    return out


def outline(image: Image.Image, opacity: float, width: int = 2) -> Image.Image:
    solid = image.getchannel("A").point(lambda a: 255 if a > 40 else 0)
    eroded = solid.filter(ImageFilter.MinFilter(2 * width + 1))
    edge = ImageChops.subtract(solid, eroded).point(lambda v: int(v * opacity))
    out = Image.new("RGBA", image.size, (255, 255, 255, 255))
    out.putalpha(edge)
    return out


def text(draw: ImageDraw.ImageDraw, xy, content: str, font, anchor: str = "mm", fill="white", weight: int = 1) -> None:
    """Outlined text. weight 1 thickens Lato Regular a little (the designs use a heavier face for numbers)."""
    draw.text(xy, content, font=font, fill=(0, 0, 0), anchor=anchor, stroke_width=2 + weight)
    draw.text(xy, content, font=font, fill=fill, anchor=anchor, stroke_width=weight, stroke_fill=fill)


def fit_font(draw: ImageDraw.ImageDraw, lines: list[str], max_width: int, start: int = 17) -> ImageFont.FreeTypeFont:
    size = start
    while size > 9:
        font = lato(size)
        if max(draw.textlength(line, font=font) for line in lines) <= max_width:
            return font
        size -= 1
    return lato(9)


def sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float) -> None:
    """A gold four-point star, like the sparkles in the free square."""
    k = r * 0.26
    draw.polygon([(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
                  (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)], fill=GOLD)


def cluster_layout(count: int, box: tuple[int, int, int, int]) -> list[tuple[float, float, float]]:
    """(x, y, size) for each sprite of a header cluster, drawn in order (later ones overlap earlier ones)."""
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    if count <= 0:
        return []
    if count == 1:
        return [((x0 + x1) / 2, (y0 + y1) / 2, float(min(width, height)))]
    rows = 1 if count <= 3 else 2 if count <= 8 else 3
    counts = [count // rows + (1 if r < count % rows else 0) for r in range(rows)]
    widest = max(counts)
    size = min(width / widest * 1.3, height / rows * 1.3 if rows > 1 else height, 118.0)
    out = []
    for r, per_row in enumerate(counts):
        cy = y0 + (r + 0.5) * height / rows
        cy = min(max(cy, y0 + size / 2), y1 - size / 2)  # keep whole sprites inside the header
        stagger = (width / (widest * 5)) * (1 if r % 2 else -1) if rows > 1 else 0
        for j in range(per_row):
            out.append((x0 + (j + 0.5) * width / per_row + stagger, cy, size))
    return out


def bonus_block_layout(draw: ImageDraw.ImageDraw, lines: list[str], dual: bool = False) -> dict:
    """Where the extended mode's bonus text sits: centred on the Lvl 35 cell's text (which is wider on dual
    days, where two values follow the label), shrunk to fit."""
    font = fit_font(draw, lines, BONUS_MAX_W)
    widths = [draw.textlength(line, font=font) for line in lines]
    return {"centre_x": BONUS_CENTRES[dual], "font": font, "widths": widths, "max_width": BONUS_MAX_W}


def hero_band(hero: Image.Image, top: float = 0.30, bottom: float = 0.77) -> Image.Image:
    """The middle of a news header, between the Pokémon GO logo and the Community Day banner."""
    hero = hero.convert("RGB")
    band = hero.crop((0, int(hero.height * top), hero.width, int(hero.height * bottom)))
    return band.resize((W, max(1, round(band.height * W / band.width))), Image.LANCZOS)


# ---- renderer ----------------------------------------------------------------------------------
class PillowImageGenerator:
    def __init__(self, silhouette_style: str = "outline", hero_top: float = 0.30, hero_bottom: float = 0.77,
                 mirror_right: bool = True, year_end_hero_max_height: int = 300) -> None:
        self.silhouette_style = silhouette_style
        self.year_end_hero_max_height = year_end_hero_max_height
        self.hero_top, self.hero_bottom = hero_top, hero_bottom
        self.mirror_right = mirror_right

    def generate(self, card: Card, assets: RenderAssets, extended: bool = False) -> bytes:
        if card.layout == "monthly":
            image = self._monthly(card, assets, extended)
        else:
            image = self._year_end(card, assets)
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG", optimize=True)
        return out.getvalue()

    # -- shared pieces
    def _background(self, size: tuple[int, int], assets: RenderAssets, base: RGB) -> Image.Image:
        width, height = size
        if assets.hero is not None:
            band = hero_band(assets.hero, self.hero_top, self.hero_bottom)
            canvas = band.resize((width, height), Image.LANCZOS).filter(ImageFilter.GaussianBlur(9))
            canvas = Image.blend(canvas, Image.new("RGB", canvas.size, (0, 0, 0)), 0.18).convert("RGBA")
            fade = Image.new("L", (width, band.height), 255)
            fd = ImageDraw.Draw(fade)
            for i in range(10):
                fd.line([(0, band.height - 1 - i), (width, band.height - 1 - i)], fill=int(255 * i / 10))
            canvas.paste(band.convert("RGBA"), (0, 0), fade)
            return canvas
        canvas = Image.new("RGBA", size)
        d = ImageDraw.Draw(canvas)
        for y in range(height):
            f = 0.55 - 0.37 * (y / height)
            d.line([(0, y), (width, y)], fill=shade(base, f) + (255,))
        return canvas

    @staticmethod
    def _hero_cover(size: tuple[int, int], hero: Image.Image) -> Image.Image:
        """The news header as a soft, darkened backdrop for the roundup card (its own art is too busy to read over)."""
        width, height = size
        hero = hero.convert("RGB")
        ratio = max(width / hero.width, height / hero.height)
        cover = hero.resize((int(hero.width * ratio) + 1, int(hero.height * ratio) + 1), Image.LANCZOS)
        left, top = (cover.width - width) // 2, (cover.height - height) // 2
        cover = cover.crop((left, top, left + width, top + height)).filter(ImageFilter.GaussianBlur(7))
        return Image.blend(cover, Image.new("RGB", cover.size, (8, 12, 18)), 0.45).convert("RGBA")

    @staticmethod
    def _attack_chip(canvas: Image.Image, attack, x0: int, y0: int, x1: int, y1: int) -> None:
        """[evolved Pokémon] [white box: type icon + attack name], drawn inside the rectangle."""
        height = y1 - y0
        if attack.evolution is not None:
            put_centered(canvas, fit(attack.evolution, height, height), x0 + height / 2, (y0 + y1) / 2)
        draw = ImageDraw.Draw(canvas)
        left = x0 + height + 2
        draw.rounded_rectangle((left, y0 + 3, x1, y1 - 3), radius=6, fill=(250, 250, 250, 235))
        x = left + 5
        if attack.move_icon is not None:
            icon = fit(attack.move_icon, 22, 16)
            put_centered(canvas, icon, x + 11, (y0 + y1) / 2)
            x += 25
        font = fit_font(draw, [attack.move_name], x1 - 4 - x, start=14)
        draw.text((x, (y0 + y1) / 2 + 1), attack.move_name, font=font, fill=(40, 62, 74), anchor="lm")

    def _header(self, canvas: Image.Image, assets: RenderAssets, logo_y: int = 3, boxes=HEADER_BOXES,
                pill_y: int = 4, logo_scale: float = 1.0) -> None:
        if assets.hero is not None:
            self._hero_header(canvas, assets)
            return
        logo = _asset("logo.png")
        if logo_scale != 1.0:
            logo = logo.resize((int(logo.width * logo_scale), int(logo.height * logo_scale)), Image.LANCZOS)
        put(canvas, logo, ((W - logo.width) // 2, logo_y))
        labelled = bool(assets.day_labels and assets.left and assets.right)
        sides = (assets.left, assets.right)
        for side, (sprites, box, mirrored) in enumerate(zip(sides, boxes, (False, self.mirror_right))):
            x0, y0, x1, y1 = box
            if labelled:
                y0 = max(y0, pill_y + PILL_H + 2)  # the sprites start below the Day pill, never under it
            owners = [a for a in assets.attacks if (a.owner >= len(assets.left)) == bool(side)] if assets.attacks else []
            owners = owners[:2]
            chip_h = CHIP_H if owners else 0
            for i, attack in enumerate(owners):  # featured evolution attacks under the sprite(s) of that side
                top = y1 - chip_h * (len(owners) - i)
                self._attack_chip(canvas, attack, x0, top, x1, top + chip_h)
            for sprite, (x, y, size) in zip(sprites, cluster_layout(len(sprites), (x0, y0, x1, y1 - chip_h * len(owners)))):
                layer = fit(ImageOps.mirror(sprite) if mirrored else sprite, int(size), int(size))
                put_centered(canvas, layer, x, y)
        if labelled:
            draw = ImageDraw.Draw(canvas)
            for label, colour, x in zip(assets.day_labels, PILL_COLOURS, (6, W - 6 - 62)):
                draw.rounded_rectangle((x, pill_y, x + 62, pill_y + PILL_H), radius=11, fill=colour)
                draw.text((x + 31, pill_y + PILL_H // 2), label, font=lato(15), fill="white", anchor="mm")

    def _hero_header(self, canvas: Image.Image, assets: RenderAssets) -> None:
        """Logo on the left, the post's own artwork (phone + Pokémon) in the middle, flanked by the normal and shiny
        sprites; the featured evolution(s) and their attacks sit on the right."""
        logo = _asset("logo.png")
        logo = logo.resize((int(logo.width * 0.78), int(logo.height * 0.78)), Image.LANCZOS)
        put(canvas, logo, (2, 14))
        for sprites, cx, mirrored in ((assets.left, 167, False), (assets.right, 342, self.mirror_right)):
            for sprite in sprites[:1]:
                layer = fit(ImageOps.mirror(sprite) if mirrored else sprite, 78, 104)
                put_centered(canvas, layer, cx, 80)
        attacks = assets.attacks[:2]
        if len(attacks) == 1:
            attack = attacks[0]
            if attack.evolution is not None:
                put_centered(canvas, fit(attack.evolution, 118, 118), 448, 62)
            draw = ImageDraw.Draw(canvas)
            draw.rounded_rectangle((392, 112, 508, 135), radius=6, fill=(250, 250, 250, 235))
            x = 398
            if attack.move_icon is not None:
                put_centered(canvas, fit(attack.move_icon, 24, 18), x + 12, 123)
                x += 28
            font = fit_font(draw, [attack.move_name], 508 - 6 - x, start=15)
            draw.text((x, 124), attack.move_name, font=font, fill=(40, 62, 74), anchor="lm")
        else:  # two attacks (e.g. a fast and a charged one): two stacked rows, sprite above its attack box
            for row, attack in enumerate(attacks):
                top = 4 + row * 68
                if attack.evolution is not None:
                    put_centered(canvas, fit(attack.evolution, 80, 40), 448, top + 20)
                self._attack_chip_box(canvas, attack, 386, top + 42, 510, top + 64)

    @staticmethod
    def _attack_chip_box(canvas: Image.Image, attack, x0: int, y0: int, x1: int, y1: int) -> None:
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=6, fill=(250, 250, 250, 235))
        x = x0 + 5
        if attack.move_icon is not None:
            put_centered(canvas, fit(attack.move_icon, 22, 16), x + 11, (y0 + y1) / 2)
            x += 25
        font = fit_font(draw, [attack.move_name], x1 - 4 - x, start=14)
        draw.text((x, (y0 + y1) / 2 + 1), attack.move_name, font=font, fill=(40, 62, 74), anchor="lm")

    @staticmethod
    def _cell(canvas: Image.Image, box, colour: RGB) -> None:
        overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay).rectangle(box, fill=colour + (150,), outline=(0, 0, 0, 200), width=2)
        canvas.alpha_composite(overlay)

    # -- monthly
    def _monthly(self, card: Card, assets: RenderAssets, extended: bool) -> Image.Image:
        colours = (assets.colours or DEFAULT_COLOURS) + DEFAULT_COLOURS
        height = EXTENDED_H if extended else COMPACT_H
        mix = tuple(sum(c[i] for c in colours[:2]) // 2 for i in range(3))
        canvas = self._background((W, EXTENDED_H), assets, mix)  # type: ignore[arg-type]
        self._header(canvas, assets)

        for index in range(9):
            col, row = index % 3, index // 3
            self._cell(canvas, (GRID_X[col], GRID_Y[row], GRID_X[col + 1], GRID_Y[row + 1]), colours[index % 2])
        draw = ImageDraw.Draw(canvas)
        first_font, tag_font = lato(19), lato(30)

        for index, cell in enumerate(card.cells):
            col, row = index % 3, index // 3
            x0, x1, y0, y1 = GRID_X[col], GRID_X[col + 1], GRID_Y[row], GRID_Y[row + 1]
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            if cell.free:
                for dx, dy, r in ((-62, -30, 15), (-40, 0, 12), (-68, 8, 9)):
                    sparkle(draw, cx + dx, cy + dy, r)
                box = (cx - 34, y0 + 8, x1 - 6, y1 - 8)
                count = max(1, len(assets.centre))
                for n, sprite in enumerate(assets.centre):
                    slot_w = (box[2] - box[0]) // count
                    ghost = outline(fit(sprite, slot_w, box[3] - box[1]), 0.9)
                    put_centered(canvas, ghost, box[0] + slot_w * (n + 0.5), (box[1] + box[3]) / 2)
                continue
            first, extras = cell.lines[0], cell.lines[1:]
            text(draw, (cx, cy - (16 if extras else 0)), first, first_font)
            for extra in extras:
                if len(extra) == 1:  # gender
                    put_centered(canvas, fit(gender_icon(extra), 40, 40), cx, cy + 24)
                elif is_tag(extra):
                    text(draw, (cx, cy + 22), extra, tag_font, fill=clue_fill(extra))
                else:
                    text(draw, (cx, cy + 20), extra, first_font, fill=clue_fill(extra))

        if extended:
            self._extended(canvas, draw, assets, colours)
        return canvas.crop((0, 0, W, height))

    def _extended(self, canvas: Image.Image, draw: ImageDraw.ImageDraw, assets: RenderAssets, colours: list[RGB]) -> None:
        if assets.lineup:
            self._lineup(canvas, draw, assets, colours)
            return
        tables = assets.cp_tables
        if not tables:
            return
        dual = len(tables) >= 2
        # badge and the three headline CPs
        put(canvas, _asset("icons/badge.png"), (3, 466))
        for (level, x), icon in zip(HEADLINES.items(), ("binoculars", "egg_raid", "wb")):
            put_centered(canvas, _asset(f"icons/{icon}.png"), x, 505)
            if not dual:
                text(draw, (x, 548), str(tables[0].get(level, "")), lato(32))
                continue
            for n in range(2):
                cell = (x - 56 + 56 * n, 532, x + 56 * n, 564)
                draw.rectangle(cell, fill=shade(colours[n], 0.7))
                text(draw, ((cell[0] + cell[2]) // 2, 548), str(tables[n].get(level, "")), lato(22), weight=0)

        # the table: stripes tinted from the featured colours
        label_font = lato(15)
        value_font = lato(16 if dual else 19)
        for level in range(1, 36):
            col, row = (level - 1) // 10, (level - 1) % 10
            x0, y0 = COL_X0[col], TABLE_TOP + ROW_H * row
            y1 = y0 + ROW_H
            stripe = shade(colours[row % 2], 0.42) if not dual else ((26, 36, 46) if row % 2 == 0 else (40, 54, 68))
            draw.rectangle((x0, y0, x0 + COL_W, y1 - 1), fill=stripe)
            draw.text((x0 + 4, (y0 + y1) / 2), f"Lvl {level}", font=label_font, fill="white", anchor="lm")
            if not dual:
                text(draw, (x0 + COL_W - 12, (y0 + y1) / 2 + 1), str(tables[0][level]), value_font, anchor="rm")
                continue
            cell_w = (COL_W - LABEL_W) // 2
            for n in range(2):
                left = x0 + LABEL_W + cell_w * n
                draw.rectangle((left, y0, left + cell_w, y1 - 1), fill=shade(colours[n], 0.62 if row % 2 else 0.5))
                text(draw, (left + cell_w - 3, (y0 + y1) / 2 + 1), str(tables[n][level]), value_font, anchor="rm", weight=0)
        # what identifies each value column: its form's own type icon(s) (one, or two for a dual type), a male/female icon, or the
        # Pokémon's artwork. Nothing when one column is shared by forms with different typings.
        cell_w = (COL_W - LABEL_W) // 2
        for n in range(2 if dual else 1):
            centre = COL_X0[0] + LABEL_W + (cell_w * (n + 0.5) if dual else (COL_W - LABEL_W) / 2)
            if assets.marker == "gender":
                symbol = assets.column_genders[n] if n < len(assets.column_genders) else None
                icon = gender_icon(symbol) if symbol else None
                if icon is not None:
                    put_centered(canvas, fit(icon, 26, 26), centre, 556)
                continue
            icons = assets.type_icons[n] if (assets.marker != "none" and n < len(assets.type_icons)) else []
            if assets.marker == "pokemon":
                for icon in icons[:1]:
                    put_centered(canvas, fit(icon, cell_w - 2 if dual else 44, 34), centre, 554)
                continue
            width = 20 if (dual and len(icons) > 1) else (26 if len(icons) > 1 else 36)
            for k, icon in enumerate(icons[:2]):
                offset = (k - (len(icons[:2]) - 1) / 2) * (width + 2)
                put_centered(canvas, fit(icon, width, 22), centre + offset, 556)

        # bonus block: icons + text, centred on the Lvl 35 text and sized to fit
        lines = ["Mega Evolve", "Same Typing", "Get Bonus Candy"]
        layout = bonus_block_layout(draw, lines, dual)
        row_mid = lambda r: TABLE_TOP + ROW_H * (r + 0.5)  # noqa: E731
        icons = fit(_asset("icons/bonus.png"), BONUS_MAX_W - 14, 30)
        put_centered(canvas, icons, layout["centre_x"], TABLE_TOP + ROW_H * 6.2)
        for line, r in zip(lines, (7, 8, 9)):
            text(draw, (layout["centre_x"], row_mid(r)), line, layout["font"], weight=0)

    def _lineup(self, canvas: Image.Image, draw: ImageDraw.ImageDraw, assets: RenderAssets, colours: list[RGB]) -> None:
        """Extended section for an event with more stat profiles than a table has columns (e.g. the four Pumpkaboo sizes): one
        row per profile, in the manner of the year-end roundup, with its artwork, name and max-IV CP at the headline levels."""
        levels = tuple(assets.lineup[0].cps)
        top, row_h, label_x = 470, 50, 62
        value_xs = [270 + 62 * i for i in range(len(levels))]
        put(canvas, _asset("icons/badge.png"), (3, 466))
        for level, x in zip(levels, value_xs):
            text(draw, (x, top + 14), f"Lvl {level}", lato(16), weight=0)
        top += 34
        for n, row in enumerate(assets.lineup):
            y0 = top + row_h * n
            draw.rectangle((3, y0, W - 4, y0 + row_h - 2), fill=shade(colours[n % 2], 0.5 if n % 2 else 0.62))
            if row.icon is not None:
                put_centered(canvas, fit(row.icon, 56, row_h - 6), 34, y0 + row_h / 2)
            font = fit_font(draw, [row.label], 150, start=18)
            draw.text((label_x + 8, y0 + row_h / 2), row.label, font=font, fill="white", anchor="lm")
            for level, x in zip(levels, value_xs):
                text(draw, (x, y0 + row_h / 2 + 1), str(row.cps[level]), lato(20), weight=0)
        if assets.lineup_more:
            y = top + row_h * len(assets.lineup) + 12
            text(draw, (W // 2, y), f"+{assets.lineup_more} more with different stats", lato(15), weight=0)

    # -- year end
    def _year_end(self, card: Card, assets: RenderAssets) -> Image.Image:
        columns, rows = card.columns, len(card.cells) // card.columns
        cell_w, label_h, cell_h, left = 156, 24, 124, 23
        hero = assets.hero
        if hero is not None:
            # The post's header image is shown whole, full width and un-blurred, at the top. The logo and the Day 1 / Day 2
            # sprite clusters sit in a strip directly beneath it so nothing covers the artwork.
            hero_h = min(self.year_end_hero_max_height, round(W * hero.height / hero.width))
            header_h = hero_h + ROUNDUP_STRIP_H
        else:
            header_h = HEADER_H
        top = header_h + 4
        height = top + rows * (label_h + cell_h) + PAD
        if hero is not None:
            canvas = self._hero_cover((W, height), hero)  # soft, darkened copy as the backdrop behind the strip and grid
            canvas.paste(ImageOps.fit(hero.convert("RGB"), (W, hero_h), Image.LANCZOS), (0, 0))
            strip = ((6, hero_h + 6, 190, hero_h + ROUNDUP_STRIP_H - 4), (324, hero_h + 6, 508, hero_h + ROUNDUP_STRIP_H - 4))
            self._header(canvas, replace(assets, hero=None), logo_y=hero_h + 4, boxes=strip, pill_y=hero_h + 6, logo_scale=0.78)
        else:
            canvas = self._background((W, height), RenderAssets(), (70, 84, 104))
            self._header(canvas, assets)
        colours = YEAR_END_COLOURS
        for index in range(len(card.cells)):
            col, row = index % columns, index // columns
            x0, y0 = left + col * cell_w, top + row * (label_h + cell_h) + label_h
            self._cell(canvas, (x0, y0, x0 + cell_w, y0 + cell_h), colours[(row + col) % 2])

        draw = ImageDraw.Draw(canvas)
        line_font, small_font, tag_font = lato(19), lato(17), lato(27)
        for index, cell in enumerate(card.cells):
            col, row = index % columns, index // columns
            x0, y0 = left + col * cell_w, top + row * (label_h + cell_h) + label_h
            cx, cy = x0 + cell_w // 2, y0 + cell_h // 2
            sprite = assets.cell_sprites.get(index)
            if sprite is not None:
                art = fit(sprite, cell_w - 14, cell_h - 8)
                ghost = silhouette(art, 0.2) if self.silhouette_style == "fill" else outline(art, 0.9)
                put_centered(canvas, ghost, cx, cy)
            if cell.label:
                font = fit_font(draw, [cell.label], cell_w - 6, start=17)
                text(draw, (cx, y0 - label_h // 2), cell.label, font, weight=0)
            if cell.placeholder:  # an unused roundup square: sparkles (as in the free square), no Pokémon, no CP
                for dx, dy, r in ((-30, -14, 22), (14, 6, 30), (-10, 32, 15), (38, -34, 13), (-44, 24, 11)):
                    sparkle(draw, cx + dx, cy + dy, r)
                continue
            first, extras = cell.lines[0], cell.lines[1:]
            text(draw, (cx, cy - (14 if extras else 0)), first, line_font)
            for extra in extras:
                if len(extra) == 1:
                    put_centered(canvas, fit(gender_icon(extra), 36, 36), cx, cy + 24)
                elif is_tag(extra):
                    text(draw, (cx, cy + 20), extra, tag_font, fill=clue_fill(extra))
                else:
                    text(draw, (cx, cy + 18), extra, small_font, fill=clue_fill(extra))
        return canvas
