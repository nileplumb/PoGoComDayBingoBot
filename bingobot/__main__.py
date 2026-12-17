from __future__ import annotations

import json
import logging
import os

from .imaging import IMAGE_GENERATORS, UiconsProvider
from .config_files import ensure_user_configs
from .logging_setup import configure
from .verify.ocr import TesseractOcr, sweep_temp, tesseract_available
from .scraping import HttpClient
from .scraping.pogo_news import PogoNewsScraper
from .service import BingoService, load_yaml
from .settings import Settings
from .stats import StatsProvider
from pathlib import Path
from .store import JsonStore

SCRAPERS = {"pogo_news": PogoNewsScraper}


def _renderer(cfg: dict):
    options = {k: v for k, v in cfg.items() if k != "type"}
    return IMAGE_GENERATORS[cfg.get("type", "pillow")](**options)


def build_service(settings: Settings, ocr=None) -> BingoService:
    cfg = settings.config_dir
    sources = load_yaml(cfg / "sources.yaml")
    http_cfg = sources.get("http", {})
    http = HttpClient(
        settings.user_agent,
        settings.data_dir,
        ttl_s=int(http_cfg.get("cache_ttl_s", 21600)),
        min_interval_s=float(http_cfg.get("min_interval_s", 2.0)),
        retries=int(http_cfg.get("retries", 3)),
    )
    stats = StatsProvider(
        sources.get("stats_sources", []),
        settings.data_dir,
        http,
        Path(__file__).parent / "stats" / "snapshot.json",
        min_species=int(sources.get("stats_min_species", 400)),
        supplementary_sources=sources.get("supplementary_sources", []),
    )
    scraper_cfg = sources.get("scraper", {})
    scraper = SCRAPERS[scraper_cfg.get("type", "pogo_news")](http, scraper_cfg)
    return BingoService(
        store=JsonStore(settings.data_dir / "state.json"),
        stats=stats,
        scraper=scraper,
        icons=UiconsProvider(http),
        renderer=_renderer(sources.get("imaging", {})),
        rules=load_yaml(cfg / "squares.yaml"),
        default_uicons_url=settings.default_uicons_url or sources.get("uicons", {}).get("default_url"),
        default_type_uicons_url=settings.default_type_uicons_url or sources.get("type_uicons", {}).get("default_url"),
        seed_salt=settings.seed_salt,
        messages=load_yaml(cfg / "messages.yaml"),
        ocr=ocr,
        community=load_yaml(cfg / "community.yaml"),
    )


def main() -> None:
    from .bot import BingoBot  # imported here so the rest can be used (and tested) without discord.py

    settings = Settings.from_env()
    configure(settings.log_level, settings.log_json, settings.log_file, settings.log_max_mb, settings.log_backups)
    log = logging.getLogger(__name__)
    # Screenshots are read in memory; Tesseract's own temp files go to a private folder that is swept regularly.
    temp_dir = settings.data_dir / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temp_dir.resolve())
    sweep_temp(temp_dir, 0)
    ocr = TesseractOcr() if tesseract_available() else None
    if ocr is None:
        log.warning("Tesseract not found: cards work, but /bingo submit is disabled (see README: Verification)")
    ensure_user_configs(settings.config_dir)
    service = build_service(settings, ocr)
    jobs = load_yaml(settings.config_dir / "jobs.yaml").get("jobs", [])
    log.info("starting", extra={"jobs": len(jobs), "screenshot_checking": ocr is not None})
    BingoBot(service, jobs, temp_dir).run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
