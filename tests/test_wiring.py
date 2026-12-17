"""Smoke test: the real config files + bundled snapshot wire up and render a card (no network)."""

import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from helpers import ROOT
from stubs import StubIcons

from bingobot.__main__ import build_service
from bingobot.config_files import ensure_user_configs
from bingobot.service import NotJoinedError, load_yaml
from bingobot.settings import Settings


class WiringTests(unittest.TestCase):
    def test_real_config_builds_and_renders(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "config"
            ensure_user_configs(config_dir)  # first run: the live files are created from the shipped examples
            settings = Settings(
                discord_token="x", data_dir=Path(tmp), config_dir=config_dir, user_agent="Test/1",
                seed_salt="s", default_uicons_url=None, log_level="INFO", log_json=False,
                log_file=None, log_max_mb=5, log_backups=5,
            )
            service = build_service(settings)
            service.icons = StubIcons()
            service.set_manual_theme(1, ["Gible"], None, "monthly")
            service.join(1, 123)
            png = service.render_card(1, 123).png
            self.assertEqual(Image.open(io.BytesIO(png)).size, (514, 482))
            self.assertEqual(Image.open(io.BytesIO(service.render_card(1, 123, extended=True).png)).size, (514, 816))
            service.set_manual_theme(1, ["Seedot", "Gible", "Abra", "Piplup", "Weedle", "Gastly", "Porygon", "Magikarp", "Deino", "Rhyhorn"], None, "year_end")
            with self.assertRaises(NotJoinedError):  # a new event: nobody is opted in automatically
                service.render_card(1, 123)
            service.join(1, 123)
            self.assertEqual(service.render_card(1, 123).card.layout, "year_end")

    def test_config_files_are_valid(self):
        jobs = load_yaml(ROOT / "config/jobs.example.yaml")["jobs"]
        self.assertEqual({j["kind"] for j in jobs}, {"refresh_stats", "refresh_theme", "cleanup"})
        sources = load_yaml(ROOT / "config/sources.example.yaml")
        self.assertTrue(all(s["url"].startswith("https://") for s in sources["stats_sources"]))
        community = load_yaml(ROOT / "config/community.example.yaml")
        self.assertEqual((community["staff_role_ids"], community["staff_user_ids"], community["retention_days"]), ([], [], 7))
        rules = load_yaml(ROOT / "config/squares.example.yaml")
        self.assertEqual(len(rules["monthly"]["cells"]), 9)
        self.assertEqual(rules["year_end"]["columns"] * rules["year_end"]["rows"], 12)
        self.assertEqual(rules["min_level"], 6)


if __name__ == "__main__":
    unittest.main()
