import io
import unittest

import yaml
from PIL import Image, ImageFilter, ImageOps

from helpers import ROOT, bundled_stats, fake_sprite, load_hero, pixels
from stubs import StubHttp, png_bytes

from bingobot.cards import Card, CardGenerator, Cell
from bingobot.imaging import PillowImageGenerator, RenderAssets, UiconsProvider, normalise_uicons_base
from bingobot.imaging.colours import dominant_colour
from bingobot.imaging.icons import type_icon
from bingobot.imaging import pillow_renderer as pr
from bingobot.models import PokemonRef, Theme

STATS = bundled_stats()
GEN = CardGenerator(STATS, yaml.safe_load((ROOT / "config/squares.yaml").read_text()))
RENDER = PillowImageGenerator()
HERO = load_hero()


def decode(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


def monthly_card(key="GIBLE", user=1):
    theme = Theme("monthly", "t", "k", [PokemonRef(key.title(), key, STATS.species[key].dex)])
    return GEN.generate(theme, 1, user, "s")


def year_card():
    keys = ["SEEDOT", "RHYHORN", "ABRA", "PIPLUP", "CHARMANDER", "GASTLY", "PORYGON", "WEEDLE", "MAGIKARP", "GIBLE", "DEINO", "MAGMAR"]
    theme = Theme("year_end", "t", "year-end-2026", [PokemonRef(k.title(), k, STATS.species[k].dex) for k in keys])
    return GEN.generate(theme, 1, 1, "s")


def basic_assets(**extra):
    return RenderAssets(left=[fake_sprite()], right=[fake_sprite(shiny=True)], centre=[fake_sprite()], **extra)


class SizeTests(unittest.TestCase):
    def test_compact_is_the_default_and_drops_everything_beneath_the_squares(self):
        png = RENDER.generate(monthly_card(), basic_assets())
        self.assertEqual(decode(png).size, (514, 482))  # grid bottom (476) + 6px padding

    def test_extended_adds_the_table_section(self):
        assets = basic_assets(cp_tables=[GEN.cp_table("GIBLE")])
        compact = decode(RENDER.generate(monthly_card(), assets)).convert("RGB")
        extended = decode(RENDER.generate(monthly_card(), assets, extended=True)).convert("RGB")
        self.assertEqual(extended.size, (514, 816))
        # identical above the badge, so extended is purely additive
        self.assertEqual(compact.crop((0, 0, 514, 460)).tobytes(), extended.crop((0, 0, 514, 460)).tobytes())

    def test_year_end_is_portrait_with_nothing_underneath(self):
        self.assertEqual(decode(RENDER.generate(year_card(), RenderAssets())).size, (514, 746))

    def test_extended_flag_is_harmless_for_year_end(self):
        self.assertEqual(decode(RENDER.generate(year_card(), RenderAssets(), extended=True)).size, (514, 746))


class DesignTests(unittest.TestCase):
    def test_lato_is_the_text_font(self):
        self.assertEqual(pr.lato(20).getname()[0], "Lato")
        fonts = {p.name for p in (pr.ASSETS / "fonts").iterdir()}
        self.assertIn("Lato-Regular.ttf", fonts)
        self.assertNotIn("Helvetica-Bold.ttf", fonts)  # replaced by Lato

    def test_supplied_logo_is_used(self):
        with Image.open(pr.ASSETS / "logo.png") as logo:
            self.assertEqual(logo.size, (159, 141))
        bare = decode(RENDER.generate(monthly_card(), RenderAssets())).convert("RGB")
        self.assertGreater(sum(1 for px in pixels(bare.crop((180, 5, 335, 140))) if px[0] > 230 and px[1] > 180 and px[2] < 90), 200)

    def test_squares_use_the_supplied_colours_alternating(self):
        green, blue = (60, 200, 60), (40, 60, 220)
        img = decode(RENDER.generate(monthly_card(), basic_assets(colours=[green, blue]))).convert("RGB")
        centre = img.getpixel((190, 300))  # free square: even index -> first colour
        top_middle = img.getpixel((190, 160))
        self.assertGreater(centre[1], centre[2])  # greenish
        self.assertGreater(top_middle[2], top_middle[1] - 5)  # bluish

    def test_dominant_colour(self):
        grey = dominant_colour(fake_sprite((120, 124, 130)))
        orange = dominant_colour(fake_sprite((235, 150, 30)))
        self.assertLess(max(grey) - min(grey), 20)
        self.assertTrue(orange[0] > orange[1] > orange[2])
        self.assertEqual(dominant_colour(Image.new("RGBA", (8, 8), (0, 0, 0, 0))), pr.DEFAULT_COLOURS[0])

    def test_free_square_draws_one_outline_per_featured_pokemon(self):
        one = decode(RENDER.generate(monthly_card(), RenderAssets(centre=[fake_sprite()]))).convert("RGB")
        two = decode(RENDER.generate(monthly_card(), RenderAssets(centre=[fake_sprite(), fake_sprite((10, 200, 90))]))).convert("RGB")
        self.assertNotEqual(one.tobytes(), two.tobytes())


class HeroTests(unittest.TestCase):
    def test_band_sits_between_logo_and_banner(self):
        band = pr.hero_band(HERO)
        self.assertEqual(band.width, 514)
        self.assertAlmostEqual(band.width / band.height, 3.8, delta=0.25)  # same ratio as the header strip

        def logo_yellow(img):
            return sum(1 for px in pixels(img) if px[0] > 225 and px[1] > 175 and px[2] < 80)

        self.assertLess(logo_yellow(band) * 4, logo_yellow(HERO.resize(band.size)) + 1)  # logo/banner cropped out

    def test_hero_mode_changes_the_card_and_moves_the_logo_left(self):
        plain = decode(RENDER.generate(monthly_card(), basic_assets())).convert("RGB")
        hero = decode(RENDER.generate(monthly_card(), basic_assets(hero=HERO))).convert("RGB")
        self.assertEqual(hero.size, plain.size)
        self.assertNotEqual(plain.tobytes(), hero.tobytes())

        def yellow_x(img):
            xs = [x for x in range(0, 514) for y in range(10, 130, 3)
                  if (lambda p: p[0] > 235 and p[1] > 185 and p[2] < 70)(img.getpixel((x, y)))]
            return sum(xs) / len(xs)

        self.assertLess(yellow_x(hero), 200)  # logo now on the left
        self.assertGreater(yellow_x(plain) + 1, 200)  # centred (or shiny sprite pulls it right)

    def test_evolution_and_move_box_render(self):
        base = decode(RENDER.generate(monthly_card(), basic_assets(hero=HERO))).convert("RGB")
        full = decode(RENDER.generate(monthly_card(), basic_assets(
            hero=HERO, evolution=fake_sprite((80, 100, 70), 300), move_name="Frenzy Plant", move_icon=type_icon("grass")))).convert("RGB")
        box = full.crop((392, 112, 508, 135))
        self.assertGreater(sum(1 for px in pixels(box) if min(px) > 235), 1500)  # white move box
        self.assertNotEqual(base.crop((380, 0, 514, 140)).tobytes(), full.crop((380, 0, 514, 140)).tobytes())


class HeaderLayoutTests(unittest.TestCase):
    BOX = (6, 2, 176, 142)

    def test_single_sprite_fills_the_box(self):
        (x, y, size), = pr.cluster_layout(1, self.BOX)
        self.assertEqual((x, y), (91, 72))
        self.assertEqual(size, 140)

    def test_clusters_of_any_size_stay_inside_their_side(self):
        for count in range(2, 10):
            layout = pr.cluster_layout(count, self.BOX)
            self.assertEqual(len(layout), count)
            for x, y, size in layout:
                self.assertGreaterEqual(x - size / 2, self.BOX[0] - size * 0.35)
                self.assertLessEqual(x + size / 2, self.BOX[2] + size * 0.35)
                self.assertTrue(self.BOX[1] <= y <= self.BOX[3])
                self.assertGreaterEqual(y - size / 2, self.BOX[1] - 0.5)  # not clipped by the top edge
                self.assertLessEqual(y + size / 2, self.BOX[3] + 0.5)
                self.assertGreater(size, 30)

    def test_five_and_six_per_side_as_on_the_2021_card(self):
        self.assertEqual(len(pr.cluster_layout(5, self.BOX)), 5)
        self.assertEqual(len(pr.cluster_layout(6, self.BOX)), 6)

    def test_day_pills(self):
        assets = RenderAssets(left=[fake_sprite()] * 3, right=[fake_sprite()] * 3, day_labels=("Day 1", "Day 2"))
        img = decode(RENDER.generate(year_card(), assets)).convert("RGB")
        self.assertEqual(img.getpixel((12, 15)), pr.PILL_COLOURS[0])
        self.assertEqual(img.getpixel((514 - 12, 15)), pr.PILL_COLOURS[1])
        none = decode(RENDER.generate(year_card(), RenderAssets(left=[fake_sprite()], right=[fake_sprite()]))).convert("RGB")
        self.assertNotEqual(none.getpixel((12, 15)), pr.PILL_COLOURS[0])

    def test_right_side_sprites_are_mirrored(self):
        sprite = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        for x in range(0, 30):  # a mark on the left edge of the sprite
            for y in range(40, 60):
                sprite.putpixel((x, y), (255, 0, 255, 255))
        mirrored = decode(PillowImageGenerator().generate(monthly_card(), RenderAssets(right=[sprite]))).convert("RGB")
        plain = decode(PillowImageGenerator(mirror_right=False).generate(monthly_card(), RenderAssets(right=[sprite]))).convert("RGB")

        def magenta_x(img):
            xs = [x for x in range(338, 508) for y in range(2, 142, 2) if img.getpixel((x, y)) == (255, 0, 255)]
            return sum(xs) / len(xs)

        self.assertLess(magenta_x(plain), magenta_x(mirrored))  # mark moves to the logo-facing... right edge when mirrored


def ink_extent(img, x0, y0, x1, y1):
    """Left/right-most near-white pixels in a region (the text drawn there)."""
    region = img.crop((x0, y0, x1, y1)).convert("RGB")
    xs = [x0 + x for x in range(region.width) for y in range(region.height) if min(region.getpixel((x, y))) > 245]
    return min(xs), max(xs)


class ExtendedModeTests(unittest.TestCase):
    LVL35_ROW = (383, int(571 + 23.9 * 4) + 2, 512, int(571 + 23.9 * 5) - 2)
    BONUS_ROW = (383, 770, 512, 800)  # "Get Bonus Candy"

    def test_bonus_block_centres_follow_the_lvl_35_text(self):
        self.assertEqual(pr.BONUS_CENTRES[False], 442)  # label + one value
        self.assertEqual(pr.BONUS_CENTRES[True], 446)  # label + two values: wider text, so further right
        draw = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).Draw(Image.new("RGB", (10, 10)))
        for dual in (False, True):
            layout = pr.bonus_block_layout(draw, ["Mega Evolve", "Same Typing", "Get Bonus Candy"], dual)
            self.assertTrue(all(w <= pr.BONUS_MAX_W for w in layout["widths"]))
            self.assertLessEqual(layout["centre_x"] + max(layout["widths"]) / 2, 509)

    def assert_aligned(self, assets):
        img = decode(RENDER.generate(monthly_card(), assets, extended=True))
        lvl35, bonus = ink_extent(img, *self.LVL35_ROW), ink_extent(img, *self.BONUS_ROW)
        self.assertAlmostEqual(sum(bonus) / 2, sum(lvl35) / 2, delta=2.5, msg=f"Lvl 35 {lvl35} vs bonus {bonus}")

    def test_bonus_text_is_centred_on_the_rendered_lvl_35_text_single(self):
        self.assert_aligned(basic_assets(cp_tables=[GEN.cp_table("GIBLE")]))

    def test_bonus_text_is_centred_on_the_rendered_lvl_35_text_dual(self):
        tables = [GEN.cp_table("SANDSHREW"), GEN.cp_table("SANDSHREW_ALOLA")]
        self.assert_aligned(basic_assets(cp_tables=tables, colours=[(130, 90, 60), (60, 140, 150)]))

    def test_table_values_come_from_the_tables(self):
        table = GEN.cp_table("GIBLE")
        img_a = decode(RENDER.generate(monthly_card(), basic_assets(cp_tables=[table]), extended=True)).convert("RGB")
        changed = dict(table); changed[1] = 999
        img_b = decode(RENDER.generate(monthly_card(), basic_assets(cp_tables=[changed]), extended=True)).convert("RGB")
        self.assertNotEqual(img_a.crop((5, 571, 130, 595)).tobytes(), img_b.crop((5, 571, 130, 595)).tobytes())

    def test_dual_table_has_two_value_columns_and_type_icons(self):
        tables = [GEN.cp_table("SANDSHREW"), GEN.cp_table("SANDSHREW_ALOLA")]
        colours = [(130, 90, 60), (60, 140, 150)]
        no_icons = decode(RENDER.generate(monthly_card(), basic_assets(cp_tables=tables, colours=colours), extended=True)).convert("RGB")
        icons = [type_icon("POKEMON_TYPE_GROUND"), type_icon("POKEMON_TYPE_ICE")]
        with_icons = decode(RENDER.generate(monthly_card(), basic_assets(cp_tables=tables, colours=colours, type_icons=icons), extended=True)).convert("RGB")
        self.assertNotEqual(no_icons.crop((40, 535, 130, 570)).tobytes(), with_icons.crop((40, 535, 130, 570)).tobytes())
        a_cell, b_cell = no_icons.getpixel((50 + 14, 600)), no_icons.getpixel((50 + 50, 600))
        self.assertNotEqual(a_cell, b_cell)  # each Pokémon's column has its own highlight colour


class GenderIconTests(unittest.TestCase):
    def card_with(self, symbol):
        cells = [Cell(lines=["CP: 200-300"]) for _ in range(9)]
        cells[4] = Cell(free=True)
        cells[3] = Cell(lines=["CP: 200-300", symbol])
        return Card("monthly", "k", 3, cells)

    @staticmethod
    def count(img, target, tol=14):
        return sum(1 for px in pixels(img) if all(abs(a - b) <= tol for a, b in zip(px, target)))

    def test_supplied_round_icons_are_used(self):
        crop = (14, 254, 177, 365)
        male = decode(RENDER.generate(self.card_with("\u2642"), RenderAssets(colours=[(60, 60, 60), (60, 60, 60)]))).convert("RGB").crop(crop)
        female = decode(RENDER.generate(self.card_with("\u2640"), RenderAssets(colours=[(60, 60, 60), (60, 60, 60)]))).convert("RGB").crop(crop)
        self.assertGreater(self.count(male, (90, 138, 204)), 300)
        self.assertGreater(self.count(female, (255, 85, 85)), 300)
        self.assertLess(self.count(male, (255, 85, 85)), 20)

    def test_icon_files(self):
        self.assertEqual(pr.gender_icon("\u2642").size, (68, 68))
        self.assertIsNone(pr.gender_icon("X"))


class RepoTypeIconTests(unittest.TestCase):
    def test_type_icon_comes_from_the_repo_when_present(self):
        base = "https://raw.githubusercontent.com/nileplumb/PkmnShuffleMap/master/UICONS"
        http = StubHttp({f"{base}/type/5.png": png_bytes((40, 30))})
        icon = UiconsProvider(http).type_icon(base, "POKEMON_TYPE_GROUND")
        self.assertEqual(icon.size, (40, 30))
        self.assertEqual(http.calls, [f"{base}/type/5.png"])  # ground = 5, in the agreed numbering

    def test_falls_back_to_the_bundled_set(self):
        icon = UiconsProvider(StubHttp()).type_icon("https://example.test/UICONS", "ice")
        self.assertEqual(icon.size, type_icon("ice").size)
        self.assertIsNone(UiconsProvider(StubHttp()).type_icon("https://example.test/UICONS", "sparkly"))
        self.assertIsNone(UiconsProvider(StubHttp()).type_icon("https://example.test/UICONS", None))


class TypeIconTests(unittest.TestCase):
    def test_all_eighteen_icons_load(self):
        for name in ("normal", "fighting", "flying", "poison", "ground", "rock", "bug", "ghost", "steel",
                     "fire", "water", "grass", "electric", "psychic", "ice", "dragon", "dark", "fairy"):
            icon = type_icon(name)
            self.assertEqual(icon.mode, "RGBA", name)
            self.assertGreater(min(icon.size), 100, name)

    def test_accepts_game_master_names_and_rejects_junk(self):
        self.assertIsNotNone(type_icon("POKEMON_TYPE_GRASS"))
        self.assertIsNone(type_icon("sparkly"))
        self.assertIsNone(type_icon(None))


class ChaseClueTests(unittest.TestCase):
    def test_gold_only_for_chase_tags(self):
        self.assertEqual(pr.clue_fill("XXL"), pr.GOLD)
        self.assertEqual(pr.clue_fill("XXS"), pr.GOLD)
        for plain in ("XL", "XS", "CP: 100-200"):
            self.assertEqual(pr.clue_fill(plain), "white")

    def test_chase_card_renders_gold_text(self):
        def card(tag):
            cells = [Cell(lines=["CP: 200-300"]) for _ in range(9)]
            cells[4] = Cell(free=True)
            cells[7] = Cell(lines=["CP: 200-300", tag])
            return Card("monthly", "k", 3, cells)

        def gold_pixels(tag):
            img = decode(RENDER.generate(card(tag), RenderAssets())).convert("RGB").crop((177, 365, 339, 476))
            return sum(1 for px in pixels(img) if px[0] > 240 and 190 < px[1] < 235 and px[2] < 100)

        self.assertGreater(gold_pixels("XXL"), gold_pixels("XL") + 100)


class YearEndHeroTests(unittest.TestCase):
    """The blog header is shown whole, large and un-blurred at the top; logo and Day 1/Day 2 sprites sit under it."""

    HERO_H = round(514 * HERO.height / HERO.width)  # 16:9 -> 289
    HEIGHT = HERO_H + pr.ROUNDUP_STRIP_H + 4 + 4 * 148 + pr.PAD

    def render(self, **extra):
        assets = RenderAssets(hero=HERO, left=[fake_sprite()] * 3, right=[fake_sprite()] * 3, day_labels=("Day 1", "Day 2"), **extra)
        return decode(RENDER.generate(year_card(), assets)).convert("RGB")

    def test_card_grows_to_fit_the_header_image(self):
        self.assertEqual(self.render().size, (514, self.HEIGHT))
        plain = decode(RENDER.generate(year_card(), RenderAssets())).convert("RGB")
        self.assertEqual(plain.size, (514, 746))  # without a header image: the original layout

    def test_the_header_image_is_displayed_clearly_not_as_a_blurred_backdrop(self):
        img = self.render()
        expected = ImageOps.fit(HERO.convert("RGB"), (514, self.HERO_H), Image.LANCZOS)
        # the left part of the picture has nothing drawn over it, so it should match the (resized) original closely
        a, b = img.crop((0, 0, 150, self.HERO_H)), expected.crop((0, 0, 150, self.HERO_H))
        diff = sum(abs(x - y) for p, q in zip(pixels(a), pixels(b)) for x, y in zip(p, q)) / (150 * self.HERO_H * 3)
        self.assertLess(diff, 2.0)
        # and it is sharp: a blurred copy would differ a lot
        blurred = expected.filter(ImageFilter.GaussianBlur(7))
        blur_diff = sum(abs(x - y) for p, q in zip(pixels(a), pixels(blurred.crop((0, 0, 150, self.HERO_H)))) for x, y in zip(p, q)) / (150 * self.HERO_H * 3)
        self.assertGreater(blur_diff, diff * 3)

    def test_whole_image_is_shown_so_nothing_is_cropped_or_covered(self):
        img = self.render()
        expected = ImageOps.fit(HERO.convert("RGB"), (514, self.HERO_H), Image.LANCZOS)
        centre = (200, 0, 320, self.HERO_H)  # where the featured artwork usually sits: untouched by the logo or sprites
        a, b = img.crop(centre), expected.crop(centre)
        self.assertEqual(a.tobytes(), b.tobytes())

    def test_logo_and_day_clusters_sit_in_the_strip_underneath(self):
        img = self.render()
        yellow = [(x, y) for x in range(170, 345) for y in range(self.HERO_H, self.HERO_H + pr.ROUNDUP_STRIP_H, 3)
                  if (lambda p: p[0] > 235 and p[1] > 185 and p[2] < 70)(img.getpixel((x, y)))]
        self.assertTrue(yellow)
        pill_y = self.HERO_H + 6 + 11
        self.assertEqual(img.getpixel((12, pill_y)), pr.PILL_COLOURS[0])
        self.assertEqual(img.getpixel((514 - 12, pill_y)), pr.PILL_COLOURS[1])

    def test_the_grid_moves_down_and_the_backdrop_continues_behind_it(self):
        img = self.render()
        first_cell_y = self.HERO_H + pr.ROUNDUP_STRIP_H + 4 + 24 + 12  # inside the first square
        self.assertNotEqual(img.getpixel((60, first_cell_y)), img.getpixel((3, first_cell_y)))  # square tint vs margin backdrop
        plain_margin = decode(RENDER.generate(year_card(), RenderAssets())).convert("RGB").getpixel((3, 400))
        self.assertNotEqual(img.getpixel((3, first_cell_y)), plain_margin)  # the margin shows the (darkened) header image
        self.assertLess(max(max(px) for px in pixels(img.crop((0, self.HEIGHT - 6, 514, self.HEIGHT)))), 160)

    def test_a_shorter_cap_is_respected(self):
        short = PillowImageGenerator(year_end_hero_max_height=200)
        img = decode(short.generate(year_card(), RenderAssets(hero=HERO)))
        self.assertEqual(img.height, 200 + pr.ROUNDUP_STRIP_H + 4 + 4 * 148 + pr.PAD)

    def test_a_tall_header_image_is_capped_not_stretched(self):
        tall = Image.new("RGB", (400, 800), (10, 120, 60))
        img = decode(RENDER.generate(year_card(), RenderAssets(hero=tall)))
        self.assertEqual(img.height, 300 + pr.ROUNDUP_STRIP_H + 4 + 4 * 148 + pr.PAD)

    def test_input_assets_are_not_mutated(self):
        assets = RenderAssets(hero=HERO)
        RENDER.generate(year_card(), assets)
        self.assertIs(assets.hero, HERO)


class YearEndTests(unittest.TestCase):
    def test_outline_and_fill_styles(self):
        sprites = {i: fake_sprite() for i in range(12)}
        for style in ("outline", "fill"):
            png = PillowImageGenerator(silhouette_style=style).generate(year_card(), RenderAssets(cell_sprites=sprites))
            self.assertEqual(decode(png).size, (514, 746))

    def test_missing_sprites_do_not_break_rendering(self):
        self.assertEqual(decode(RENDER.generate(monthly_card(), RenderAssets())).size, (514, 482))

    def test_bottom_edge_is_clean(self):
        for png in (RENDER.generate(monthly_card(), RenderAssets()), RENDER.generate(year_card(), RenderAssets())):
            img = decode(png).convert("L")
            low, high = img.crop((0, img.height - 5, 514, img.height)).getextrema()
            self.assertLess(high - low, 40)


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

    def test_fetch_image_for_the_hero(self):
        http = StubHttp({"https://cdn.example/hero.jpg": png_bytes((200, 100))})
        self.assertEqual(UiconsProvider(http).fetch_image("https://cdn.example/hero.jpg").size, (200, 100))
        self.assertIsNone(UiconsProvider(StubHttp()).fetch_image("https://cdn.example/missing.jpg"))


if __name__ == "__main__":
    unittest.main()
