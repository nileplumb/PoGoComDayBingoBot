from __future__ import annotations

import json
import logging

from .imaging import IMAGE_GENERATORS, UiconsProvider
from .logging_setup import configure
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


def build_service(settings: Settings) -> BingoService:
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
    )
    scraper_cfg = sources.get("scraper", {})
    scraper = SCRAPERS[scraper_cfg.get("type", "pogo_news")](http, scraper_cfg)
    try:
        form_ids = json.loads((cfg / "form_ids.json").read_text())
    except (OSError, ValueError):
        form_ids = {}
    return BingoService(
        store=JsonStore(settings.data_dir / "state.json"),
        stats=stats,
        scraper=scraper,
        icons=UiconsProvider(http),
        renderer=_renderer(sources.get("imaging", {})),
        rules=load_yaml(cfg / "squares.yaml"),
        default_uicons_url=settings.default_uicons_url or sources.get("uicons", {}).get("default_url"),
        seed_salt=settings.seed_salt,
        messages=load_yaml(cfg / "messages.yaml"),
        form_ids=form_ids,
    )


def main() -> None:
    from .bot import BingoBot  # imported here so the rest can be used (and tested) without discord.py

    settings = Settings.from_env()
    configure(settings.log_level, settings.log_json)
    service = build_service(settings)
    jobs = load_yaml(settings.config_dir / "jobs.yaml").get("jobs", [])
    logging.getLogger(__name__).info("starting", extra={"jobs": len(jobs)})
    BingoBot(service, jobs).run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
