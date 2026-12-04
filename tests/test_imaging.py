import io
import unittest

import yaml
from PIL import Image

from helpers import ROOT, bundled_stats, fake_sprite
from stubs import StubHttp, png_bytes

from bingobot.cards import CardGenerator
from bingobot.imaging import PillowImageGenerator, RenderAssets, UiconsProvider, normalise_uicons_base
from bingobot.imaging.pillow_renderer import outline, silhouette
from bingobot.models import PokemonRef, Theme

STATS = bundled_stats()
GEN = CardGenerator(STATS, yaml.safe_load((ROOT / "config/squares.yaml").read_text()))
RENDER = PillowImageGenerator()


def decode(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


class RenderTests(unittest.TestCase):
    def test_monthly_is_portrait_png_with_content(self):
        theme = Theme("monthly", "t", "k", [PokemonRef("Gible", "GIBLE", 443)])
        card = GEN.generate(theme, 1, 1, "s")
        blank = decode(RENDER.generate(card, RenderAssets()))
        full = decode(RENDER.generate(card, RenderAssets(sprite=fake_sprite(), shiny=fake_sprite(shiny=True), cp_table=GEN.cp_table("GIBLE"))))
        self.assertEqual(full.size, (514, 816))
        self.assertEqual(full.format, "PNG")
        self.assertNotEqual(blank.tobytes(), full.tobytes())

    def test_monthly_header_sprites_land_in_header(self):
        theme = Theme("monthly", "t", "k", [PokemonRef("Gible", "GIBLE", 443)])
        card = GEN.generate(theme, 1, 1, "s")
        base = decode(RENDER.generate(card, RenderAssets())).convert("RGB")
        with_sprite = decode(RENDER.generate(card, RenderAssets(sprite=fake_sprite((255, 0, 255))))).convert("RGB")
        changed = [(x, y) for x in range(0, 514, 4) for y in range(0, 142, 4) if base.getpixel((x, y)) != with_sprite.getpixel((x, y))]
        self.assertTrue(changed)
        xs = [x for x, _ in changed]
        self.assertTrue(min(xs) >= 0 and max(xs) < 514)

    def test_year_end_is_same_size_portrait(self):
        keys = ["SEEDOT", "RHYHORN", "ABRA", "PIPLUP", "CHARMANDER", "GASTLY", "PORYGON", "WEEDLE", "MAGIKARP", "GIBLE", "DEINO", "MAGMAR"]
        theme = Theme("year_end", "t", "year-end-2026", [PokemonRef(k.title(), k, STATS.species[k].dex) for k in keys])
        card = GEN.generate(theme, 1, 1, "s")
        png = RENDER.generate(card, RenderAssets(cell_sprites={i: fake_sprite() for i in range(12)}, title="2026 Community Day Roundup"))
        self.assertEqual(decode(png).size, (514, 816))

    def test_no_footer_bar_just_a_small_matching_edge(self):
        """No credit lines, mascot or black bar: cards end 6px below the table, in the background's own tones."""
        monthly = Theme("monthly", "t", "k", [PokemonRef("Gible", "GIBLE", 443)])
        year = Theme("year_end", "t", "year-end-2026", [PokemonRef("Seedot", "SEEDOT", 273)])
        for theme in (monthly, year):
            image = decode(RENDER.generate(GEN.generate(theme, 1, 1, "s"), RenderAssets())).convert("L")
            self.assertEqual(image.size, (514, 816))
            edge = image.crop((0, 811, 514, 816))  # row 810 holds the descender of "Candy" in the template art
            low, high = edge.getextrema()
            self.assertLess(high - low, 30, f"{theme.kind}: bottom edge is not smooth")

    def test_missing_sprites_do_not_break_rendering(self):
        theme = Theme("year_end", "t", "year-end-2026", [PokemonRef("Seedot", "SEEDOT", 273)])
        card = GEN.generate(theme, 1, 1, "s")
        self.assertEqual(decode(RENDER.generate(card, RenderAssets())).size, (514, 816))

    def test_outline_style_option(self):
        theme = Theme("year_end", "t", "year-end-2026", [PokemonRef("Seedot", "SEEDOT", 273)])
        card = GEN.generate(theme, 1, 1, "s")
        png = PillowImageGenerator(silhouette_style="outline").generate(card, RenderAssets(cell_sprites={0: fake_sprite()}))
        self.assertEqual(decode(png).size, (514, 816))

    def test_silhouette_is_faint_and_outline_is_hollow(self):
        sprite = fake_sprite()
        ghost = silhouette(sprite, 0.2)
        self.assertLessEqual(ghost.getchannel("A").getextrema()[1], 52)
        edge = outline(sprite, 1.0)
        solid_pixels = sum(1 for a in sprite.getchannel("A").tobytes() if a > 40)
        edge_pixels = sum(1 for a in edge.getchannel("A").tobytes() if a > 0)
        self.assertLess(edge_pixels, solid_pixels / 3)


class UiconsTests(unittest.TestCase):
    def test_base_url_normalisation(self):
        raw = "https://raw.githubusercontent.com/nileplumb/PkmnShuffleMap/master/UICONS"
        self.assertEqual(normalise_uicons_base(raw), raw)
        self.assertEqual(normalise_uicons_base(raw + "/"), raw)
        self.assertEqual(normalise_uicons_base(raw + "/pokemon"), raw)
        self.assertEqual(normalise_uicons_base("https://github.com/nileplumb/PkmnShuffleMap/tree/master/UICONS"), raw)
        self.assertEqual(normalise_uicons_base("https://github.com/UIcons/UIcons"),
                         "https://raw.githubusercontent.com/UIcons/UIcons/HEAD")
        with self.assertRaises(ValueError):
            normalise_uicons_base("http://insecure.example/x")
        with self.assertRaises(ValueError):
            normalise_uicons_base("file:///etc")

    def test_candidates(self):
        provider = UiconsProvider(StubHttp())
        self.assertEqual(provider.candidates(PokemonRef("Pikachu", "PIKACHU", 25), False), ["25.png"])
        self.assertEqual(provider.candidates(PokemonRef("Pikachu", "PIKACHU", 25), True), ["25_s.png"])
        form = PokemonRef("Alolan Vulpix", "VULPIX_ALOLA", 37, form_id=61)
        self.assertEqual(provider.candidates(form, True), ["37_f61_s.png", "37_s.png"])
        self.assertEqual(provider.candidates(PokemonRef("Unknown"), False), [])

    def test_fetch_uses_exact_url_from_the_brief(self):
        base = "https://raw.githubusercontent.com/nileplumb/PkmnShuffleMap/master/UICONS"
        http = StubHttp({f"{base}/pokemon/25.png": png_bytes(), f"{base}/pokemon/25_s.png": png_bytes()})
        provider = UiconsProvider(http)
        self.assertIsNotNone(provider.get(base, PokemonRef("Pikachu", "PIKACHU", 25)))
        self.assertIsNotNone(provider.get(base, PokemonRef("Pikachu", "PIKACHU", 25), shiny=True))
        self.assertEqual(http.calls, [f"{base}/pokemon/25.png", f"{base}/pokemon/25_s.png"])

    def test_form_falls_back_to_base_icon(self):
        base = "https://example.test/UICONS"
        http = StubHttp({f"{base}/pokemon/37.png": png_bytes()})
        icon = UiconsProvider(http).get(base, PokemonRef("Alolan Vulpix", "VULPIX_ALOLA", 37, form_id=61))
        self.assertIsNotNone(icon)
        self.assertEqual(http.calls, [f"{base}/pokemon/37_f61.png", f"{base}/pokemon/37.png"])

    def test_nothing_found_returns_none(self):
        self.assertIsNone(UiconsProvider(StubHttp()).get("https://example.test/U", PokemonRef("X", "X", 1)))


if __name__ == "__main__":
    unittest.main()
