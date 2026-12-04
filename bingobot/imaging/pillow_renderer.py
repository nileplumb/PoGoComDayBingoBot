"""Pillow renderer.

monthly   : fills the bingo.png template (header sprites, centre outline, 3x3 text, CP table).
year_end  : composes a 3x4 portrait card using bingo.png's header over a generated gradient.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from ..cards import Card
from .base import RenderAssets

ASSETS = Path(__file__).parent / "assets"
SIZE = (514, 816)  # table ends at y=810; 6px of template background below it (5px clean) matches the side margins

# Measured from bingo.png / the Gible card.
GRID_X = [14, 177, 339, 500]
GRID_Y = [144, 254, 365, 476]
TABLE_TOP, TABLE_ROW_H, TABLE_BASELINE = 571, 23.9, 17
TABLE_RIGHT_X = [101, 236, 357, 486]
HEADLINE = {15: 169, 20: 303, 25: 437}
HEADLINE_Y = 546
HEADER_BOXES = ((8, 0, 178, 142), (336, 0, 506, 142))


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / "fonts" / name), size)


def fit(image: Image.Image, width: int, height: int) -> Image.Image:
    ratio = min(width / image.width, height / image.height)
    return image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))), Image.LANCZOS)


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


def paste_centered(canvas: Image.Image, layer: Image.Image, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    layer = fit(layer, x1 - x0, y1 - y0)
    canvas.alpha_composite(layer, (x0 + (x1 - x0 - layer.width) // 2, y0 + (y1 - y0 - layer.height) // 2))


def _text(draw: ImageDraw.ImageDraw, xy, text: str, font, anchor: str = "mm") -> None:
    draw.text(xy, text, font=font, fill="white", anchor=anchor, stroke_width=2, stroke_fill=(0, 0, 0, 200))


def _fit_font(draw: ImageDraw.ImageDraw, text: str, name: str, size: int, max_width: int) -> ImageFont.FreeTypeFont:
    while size > 9:
        font = _font(name, size)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 1
    return _font(name, 9)


class PillowImageGenerator:
    def __init__(self, template: Path | None = None, silhouette_style: str = "fill") -> None:
        self.template = Path(template) if template else ASSETS / "bingo.png"
        self.silhouette_style = silhouette_style

    def generate(self, card: Card, assets: RenderAssets) -> bytes:
        image = self._monthly(card, assets) if card.layout == "monthly" else self._year_end(card, assets)
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG", optimize=True)
        return out.getvalue()

    # ---- monthly ----------------------------------------------------------
    def _monthly(self, card: Card, assets: RenderAssets) -> Image.Image:
        canvas = Image.open(self.template).convert("RGBA")
        if canvas.size != SIZE:
            canvas = canvas.resize(SIZE, Image.LANCZOS)
        if assets.sprite is not None:
            paste_centered(canvas, assets.sprite, HEADER_BOXES[0])
        shiny = assets.shiny or assets.sprite
        if shiny is not None:
            paste_centered(canvas, ImageOps.mirror(shiny), HEADER_BOXES[1])
        draw = ImageDraw.Draw(canvas)
        line_font, big_font = _font("Helvetica-Bold.ttf", 18), _font("DejaVuSansMono.ttf", 38)

        for index, cell in enumerate(card.cells):
            col, row = index % 3, index // 3
            x0, x1, y0, y1 = GRID_X[col], GRID_X[col + 1], GRID_Y[row], GRID_Y[row + 1]
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            if cell.free:
                if assets.sprite is not None:
                    ghost = outline(fit(assets.sprite, 120, 100), 0.85)
                    canvas.alpha_composite(ghost, (cx - ghost.width // 2 + 22, cy - ghost.height // 2 + 4))
                continue
            first, extras = cell.lines[0], cell.lines[1:]
            _text(draw, (cx, cy - (16 if extras else 0)), first, line_font)
            for extra in extras:
                if len(extra) == 1:  # gender symbol
                    _text(draw, (cx, cy + 22), extra, big_font)
                else:
                    _text(draw, (cx, cy + 20), extra, line_font)

        if assets.cp_table:
            value_font = _font("Helvetica-Bold.ttf", 20)
            for level, value in assets.cp_table.items():
                col, row = (level - 1) // 10, (level - 1) % 10
                baseline = TABLE_TOP + TABLE_ROW_H * row + TABLE_BASELINE
                draw.text((TABLE_RIGHT_X[col], baseline), str(value), font=value_font, fill="white", anchor="rs")
            head_font = _font("Helvetica-Bold.ttf", 30)
            for level, x in HEADLINE.items():
                if level in assets.cp_table:
                    draw.text((x, HEADLINE_Y), str(assets.cp_table[level]), font=head_font, fill="white", anchor="mm")
        return canvas

    # ---- year end ---------------------------------------------------------
    def _year_end(self, card: Card, assets: RenderAssets) -> Image.Image:
        template = Image.open(self.template).convert("RGBA")
        if template.size != SIZE:
            template = template.resize(SIZE, Image.LANCZOS)
        # Background: gradient from the header's bottom colour down to a dark tone.
        strip = template.crop((0, 0, SIZE[0], 142))
        edge = strip.crop((0, 118, SIZE[0], 142)).resize((1, 1), Image.BOX).getpixel((0, 0))[:3]
        canvas = Image.new("RGBA", SIZE)
        gradient = ImageDraw.Draw(canvas)
        for y in range(SIZE[1]):
            t = min(1.0, y / SIZE[1])
            gradient.line([(0, y), (SIZE[0], y)], fill=tuple(int(c * (1 - 0.72 * t)) for c in edge) + (255,))
        # Fade the header into the gradient: gently under the logo, earlier at the sides
        # (the sides hold foliage that would otherwise show a hard edge).
        side, logo = Image.new("L", strip.size, 255), Image.new("L", strip.size, 255)
        sd, ld = ImageDraw.Draw(side), ImageDraw.Draw(logo)
        for y in range(142):
            sd.line([(0, y), (SIZE[0], y)], fill=int(255 * max(0.0, min(1.0, (130 - y) / 34))))
            ld.line([(0, y), (SIZE[0], y)], fill=int(255 * max(0.0, min(1.0, (141 - y) / 6))))
        columns = Image.new("L", strip.size, 0)
        ImageDraw.Draw(columns).rectangle((168, 0, 348, 142), fill=255)
        columns = columns.filter(ImageFilter.GaussianBlur(10))
        fade = Image.composite(logo, side, columns)
        canvas.paste(strip, (0, 0), fade)

        columns, rows = card.columns, len(card.cells) // card.columns
        cell_w, label_h, cell_h, left, top = 156, 24, 124, 23, 148
        overlay = Image.new("RGBA", SIZE, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        tints = [(255, 205, 40, 150), (50, 130, 235, 125)]
        for index in range(len(card.cells)):
            col, row = index % columns, index // columns
            x0, y0 = left + col * cell_w, top + row * (label_h + cell_h) + label_h
            odraw.rectangle((x0, y0, x0 + cell_w, y0 + cell_h), fill=tints[(row + col) % 2], outline=(0, 0, 0, 190), width=2)
        canvas.alpha_composite(overlay)

        draw = ImageDraw.Draw(canvas)
        line_font, small_font, big_font = _font("Helvetica-Bold.ttf", 18), _font("Helvetica-Bold.ttf", 16), _font("DejaVuSansMono.ttf", 32)
        for index, cell in enumerate(card.cells):
            col, row = index % columns, index // columns
            x0, y0 = left + col * cell_w, top + row * (label_h + cell_h) + label_h
            cx, cy = x0 + cell_w // 2, y0 + cell_h // 2
            sprite = assets.cell_sprites.get(index)
            if sprite is not None:
                ghost = outline(fit(sprite, cell_w - 14, cell_h - 8), 0.55) if self.silhouette_style == "outline" else silhouette(fit(sprite, cell_w - 14, cell_h - 8), 0.2)
                canvas.alpha_composite(ghost, (cx - ghost.width // 2, cy - ghost.height // 2))
            if cell.label:
                font = _fit_font(draw, cell.label, "Helvetica-Bold.ttf", 16, cell_w - 6)
                _text(draw, (cx, y0 - label_h // 2), cell.label, font)
            first, extras = cell.lines[0], cell.lines[1:]
            _text(draw, (cx, cy - (14 if extras else 0)), first, line_font)
            for extra in extras:
                if len(extra) == 1:
                    _text(draw, (cx, cy + 22), extra, big_font)
                else:
                    _text(draw, (cx, cy + 18), extra, small_font)

        if assets.title:
            _text(draw, (SIZE[0] // 2, 777), assets.title, _fit_font(draw, assets.title, "Helvetica-Bold.ttf", 24, 470))
            _text(draw, (SIZE[0] // 2, 803), "Weather-boosted catches start at level 6", _font("Helvetica-Bold.ttf", 13))
        return canvas
