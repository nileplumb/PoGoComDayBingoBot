"""UICONS standard: index.json as the pointer, flag order, and the shiny -> standard -> 0.png fallback chain.
Uses the real index.json from the Pokémon Home style repo (tests/fixtures/uicons_index_pkmnhome.json)."""

import copy
import json
import logging
import unittest

from helpers import ROOT
from stubs import StubHttp, png_bytes

from bingobot.imaging import icons as icons_module
from bingobot.imaging.icons import (IconIndex, RepoReport, UiconsProvider, normalise_uicons_base, pokemon_candidates,
                                    type_icon)
from bingobot.models import PokemonRef
from bingobot.scraping.http import Body, NotFoundError

BASE = "https://example.test/UICONS"
RAW = json.loads((ROOT / "tests/fixtures/uicons_index_pkmnhome.json").read_text())


class RepoHttp(StubHttp):
    """A fake UICONS server that serves exactly the files its index lists (and the index itself, unless withheld)."""

    def __init__(self, raw=RAW, serve_index=True, extra_missing=()):
        super().__init__()
        self.raw, self.serve_index, self.extra_missing = raw, serve_index, set(extra_missing)

    def get_bytes(self, url, **_kw):
        self.calls.append(url)
        path = url[len(BASE) + 1:]
        if path == "index.json":
            if not self.serve_index:
                raise NotFoundError(url)
            return Body(json.dumps(self.raw).encode())
        folder, name = path.rsplit("/", 1)
        files = self.raw.get(folder)
        if not isinstance(files, list) or name not in files or path in self.extra_missing:
            raise NotFoundError(url)
        return Body(png_bytes((48, 48)))


def ref(dex, form=None, name="x"):
    return PokemonRef(name, "KEY", dex, form_id=form)


class PointerTests(unittest.TestCase):
    ROOT_URL = "https://raw.githubusercontent.com/nileplumb/PkmnHomeIcons/master/UICONS"

    def test_the_link_to_index_json_is_the_pointer(self):
        self.assertEqual(normalise_uicons_base(self.ROOT_URL + "/index.json"), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base(self.ROOT_URL), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base(self.ROOT_URL + "/"), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base(self.ROOT_URL + "/pokemon"), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base("https://github.com/nileplumb/PkmnHomeIcons/blob/master/UICONS/index.json"), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base("https://github.com/nileplumb/PkmnHomeIcons/tree/master/UICONS"), self.ROOT_URL)
        self.assertEqual(normalise_uicons_base("https://github.com/UIcons/UIcons"), "https://raw.githubusercontent.com/UIcons/UIcons/HEAD")

    def test_unsafe_urls_are_refused(self):
        for bad in ("http://insecure.example/x", "file:///etc/passwd", "ftp://x/y"):
            with self.assertRaises(ValueError):
                normalise_uicons_base(bad)


class IndexTests(unittest.TestCase):
    def test_the_real_index_parses(self):
        index = IconIndex.from_json(RAW)
        self.assertEqual(len(index.folders["pokemon"]), 15146)
        self.assertTrue(index.has("pokemon", "0.png"))  # the substitute doll
        self.assertTrue(index.has("pokemon", "37_b1_f55_c57_s.png"))
        self.assertEqual({f"{i}.png" for i in range(1, 19)}, set(index.folders["type"]))

    def test_nested_folders_are_flattened_and_stray_entries_ignored(self):
        index = IconIndex.from_json(RAW)
        self.assertIn("raid/egg", index.folders)  # nested dict
        self.assertTrue(all(isinstance(name, str) for files in index.folders.values() for name in files))
        self.assertNotIn("0", index.folders)  # the root-level "index.html" / script-name entries

    def test_an_index_without_pokemon_is_rejected(self):
        with self.assertRaises(ValueError):
            IconIndex.from_json({"type": ["1.png"]})
        with self.assertRaises(ValueError):
            IconIndex.from_json([1, 2, 3])


class CandidateOrderTests(unittest.TestCase):
    def test_examples_from_the_standard(self):
        self.assertEqual(pokemon_candidates(3), ["3.png"])
        self.assertEqual(pokemon_candidates(3, evolution=1, shiny=True)[0], "3_e1_s.png")  # Mega Venusaur Shiny
        self.assertEqual(pokemon_candidates(3, form=950)[0], "3_f950.png")  # clone form
        self.assertEqual(pokemon_candidates(3, alignment=1)[0], "3_a1.png")  # Shadow
        self.assertEqual(pokemon_candidates(3, bread=1)[0], "3_b1.png")  # Dynamax

    def test_all_flags_use_the_standard_order(self):
        names = pokemon_candidates(3, bread=1, evolution=2, form=950, costume=3, gender=1, alignment=2, shiny=True)
        self.assertEqual(names[0], "3_b1_e2_f950_c3_g1_a2_s.png")
        self.assertEqual(names[-1], "3.png")
        self.assertEqual(len(names), 2**7)

    def test_shiny_form_then_plain_form_then_shiny_base_then_base(self):
        self.assertEqual(pokemon_candidates(27, form=52, shiny=True), ["27_f52_s.png", "27_f52.png", "27_s.png", "27.png"])
        self.assertEqual(pokemon_candidates(273, shiny=True), ["273_s.png", "273.png"])
        self.assertEqual(pokemon_candidates(273), ["273.png"])

    def test_form_id_zero_or_none_adds_no_flag(self):
        self.assertEqual(pokemon_candidates(5, form=None), pokemon_candidates(5, form=0))


class FallbackChainTests(unittest.TestCase):
    def provider(self, **kw):
        self.http = RepoHttp(**kw)
        return UiconsProvider(self.http)

    def test_exact_shiny_with_an_index_costs_one_image_request(self):
        icon = self.provider().get(BASE, ref(273), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "273_s.png")
        self.assertTrue(icon.info["uicons_exact"])
        self.assertFalse(icon.info["uicons_substitute"])
        self.assertEqual(self.http.calls, [f"{BASE}/index.json", f"{BASE}/pokemon/273_s.png"])  # no probing

    def test_regional_form_uses_its_form_id(self):
        icon = self.provider().get(BASE, ref(27, form=52), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "27_f52_s.png")

    def test_missing_shiny_falls_back_to_the_standard_icon(self):
        self.assertNotIn("905_s.png", RAW["pokemon"])  # this repo really has no 905 shiny
        icon = self.provider().get(BASE, ref(905), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "905.png")
        self.assertFalse(icon.info["uicons_exact"])
        self.assertFalse(icon.info["uicons_substitute"])

    def test_missing_pokemon_falls_back_to_the_substitute_doll(self):
        icon = self.provider().get(BASE, ref(99999), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "0.png")
        self.assertTrue(icon.info["uicons_substitute"])
        self.assertFalse(icon.info["uicons_exact"])
        self.assertEqual(self.http.calls, [f"{BASE}/index.json", f"{BASE}/pokemon/0.png"])  # the index spared the probing

    def test_unknown_form_falls_back_to_the_base_species(self):
        icon = self.provider().get(BASE, ref(37, form=99999))
        self.assertEqual(icon.info["uicons_file"], "37.png")

    def test_form_shiny_missing_prefers_the_plain_form_over_the_base_shiny(self):
        raw = copy.deepcopy(RAW)
        raw["pokemon"].remove("27_f52_s.png")
        icon = self.provider(raw=raw).get(BASE, ref(27, form=52), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "27_f52.png")  # the right form beats a shiny of the wrong form

    def test_nothing_at_all_returns_none(self):
        raw = copy.deepcopy(RAW)
        raw["pokemon"] = [n for n in raw["pokemon"] if n != "0.png" and not n.startswith("99999")]
        self.assertIsNone(self.provider(raw=raw).get(BASE, ref(99999)))

    def test_unresolved_pokemon_have_no_icon(self):
        self.assertIsNone(self.provider().get(BASE, PokemonRef("Newmon")))

    def test_an_index_entry_whose_file_is_actually_missing_moves_on(self):
        icon = self.provider(extra_missing={"pokemon/273_s.png"}).get(BASE, ref(273), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "273.png")


class ProbingWithoutAnIndexTests(unittest.TestCase):
    def provider(self):
        self.http = RepoHttp(serve_index=False)
        return UiconsProvider(self.http)

    def test_same_fallbacks_by_probing(self):
        icon = self.provider().get(BASE, ref(905), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "905.png")
        self.assertEqual(self.http.calls, [f"{BASE}/index.json", f"{BASE}/pokemon/905_s.png", f"{BASE}/pokemon/905.png"])

    def test_ends_with_the_substitute(self):
        icon = self.provider().get(BASE, ref(99999), shiny=True)
        self.assertEqual(icon.info["uicons_file"], "0.png")
        self.assertEqual(self.http.calls[-3:], [f"{BASE}/pokemon/99999_s.png", f"{BASE}/pokemon/99999.png", f"{BASE}/pokemon/0.png"])

    def test_a_broken_index_is_treated_as_no_index(self):
        class Broken(RepoHttp):
            def get_bytes(self, url, **kw):
                if url.endswith("index.json"):
                    return Body(b"<html>not json</html>")
                return super().get_bytes(url, **kw)
        provider = UiconsProvider(Broken())
        self.assertEqual(provider.get(BASE, ref(273)).info["uicons_file"], "273.png")


class IndexCachingTests(unittest.TestCase):
    def test_index_is_fetched_once_then_again_after_it_expires(self):
        http, clock = RepoHttp(), [1000.0]
        provider = UiconsProvider(http, now=lambda: clock[0])
        provider.get(BASE, ref(273))
        provider.get(BASE, ref(443))
        self.assertEqual(http.calls.count(f"{BASE}/index.json"), 1)
        clock[0] += icons_module.INDEX_TTL_S + 1
        provider.get(BASE, ref(1))
        self.assertEqual(http.calls.count(f"{BASE}/index.json"), 2)

    def test_repos_are_cached_separately(self):
        http = RepoHttp()
        provider = UiconsProvider(http)
        provider.index(BASE)
        self.assertIs(provider.index(BASE + "/index.json"), provider.index(BASE))  # the same repo however it was pasted


class TypeIconTests(unittest.TestCase):
    def test_type_icons_come_from_the_repo_by_the_agreed_numbering(self):
        http = RepoHttp()
        icon = UiconsProvider(http).type_icon(BASE, "POKEMON_TYPE_GROUND")
        self.assertEqual(icon.size, (48, 48))
        self.assertIn(f"{BASE}/type/5.png", http.calls)  # ground = 5

    def test_the_dark_icon_for_a_move_type_id_comes_from_type_17(self):
        http = RepoHttp()
        icon = UiconsProvider(http).type_icon(BASE, 17)  # Kowtow Cleave's type id, straight from the masterfile
        self.assertEqual(icon.size, (48, 48))
        self.assertIn(f"{BASE}/type/17.png", http.calls)
        self.assertNotIn(f"{BASE}/type/5.png", http.calls)

    def test_a_type_missing_from_the_index_uses_the_bundled_icon_without_a_request(self):
        raw = copy.deepcopy(RAW)
        raw["type"].remove("9.png")
        http = RepoHttp(raw=raw)
        icon = UiconsProvider(http).type_icon(BASE, "steel")
        self.assertEqual(icon.size, type_icon("steel").size)
        self.assertNotIn(f"{BASE}/type/9.png", http.calls)

    def test_without_an_index_it_probes_then_falls_back_and_warns_once(self):
        http = RepoHttp(serve_index=False, raw={**RAW, "type": []})
        provider = UiconsProvider(http)
        icons_module._WARNED_TYPE_REPOS.discard(BASE)
        with self.assertLogs("bingobot.imaging.icons", level="WARNING") as logs:
            self.assertEqual(provider.type_icon(BASE, "ice").size, type_icon("ice").size)
            provider.type_icon(BASE, "fire")
        self.assertEqual(len([r for r in logs.records if "type icons not found" in r.getMessage()]), 1)

    def test_junk_type_names_return_none(self):
        self.assertIsNone(UiconsProvider(RepoHttp()).type_icon(BASE, "sparkly"))
        self.assertIsNone(UiconsProvider(RepoHttp()).type_icon(BASE, None))


class InspectTests(unittest.TestCase):
    def test_report_for_the_real_index(self):
        report = UiconsProvider(RepoHttp()).inspect(BASE)
        self.assertTrue(report.index_found and report.usable and report.substitute)
        self.assertGreater(report.pokemon_icons, 15000)
        self.assertGreater(report.shiny_icons, 7000)
        self.assertEqual(report.type_icons, 18)
        text = report.summary()
        self.assertIn("index.json found", text)
        self.assertIn("18/18", text)
        self.assertIn("0.png present", text)

    def test_report_warns_about_a_missing_substitute_or_types(self):
        raw = copy.deepcopy(RAW)
        raw["pokemon"].remove("0.png")
        raw["type"] = raw["type"][:10]
        text = UiconsProvider(RepoHttp(raw=raw)).inspect(BASE).summary()
        self.assertIn("MISSING", text)
        self.assertIn("fall back", text)

    def test_repo_without_an_index_is_usable_if_pokemon_icons_answer(self):
        report = UiconsProvider(RepoHttp(serve_index=False)).inspect(BASE)
        self.assertEqual((report.index_found, report.sample_ok, report.usable), (False, True, True))
        self.assertIn("slower", report.summary())

    def test_a_site_that_is_not_a_uicons_repo_is_not_usable(self):
        class Empty(StubHttp):
            pass
        self.assertFalse(UiconsProvider(Empty()).inspect(BASE).usable)
        self.assertFalse(RepoReport(False, 0, 0, False, 0, False).usable)


class CheckToolTests(unittest.TestCase):
    def run_tool(self, http_cls, link):
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        import check_icons
        lines = []
        code = check_icons.run(link, http_factory=http_cls, out=lines.append)
        return code, "\n".join(lines)

    def test_report_for_a_good_repo(self):
        class Fake(RepoHttp):
            def __init__(self, *a, **k):
                super().__init__()
        link = BASE + "/index.json"
        code, text = self.run_tool(Fake, link)
        self.assertEqual(code, 0)
        self.assertIn("index.json found", text)
        self.assertIn("273_s.png", text)
        self.assertIn("substitute doll", text)
        self.assertIn("18/18 in the repo", text)

    def test_a_non_repo_is_reported(self):
        class Nothing(StubHttp):
            def __init__(self, *a, **k):
                super().__init__()
        code, text = self.run_tool(Nothing, BASE)
        self.assertEqual(code, 1)
        self.assertIn("doesn't look like a UICONS repository", text)


if __name__ == "__main__":
    unittest.main()
