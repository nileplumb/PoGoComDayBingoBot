"""Check what the scraper sees on a news page (live URL or saved HTML), or save a fixture.

    python tools/check_scrape.py https://pokemongo.com/news/community-day-december-2026
    python tools/check_scrape.py https://pokemongo.com/news/... --save tests/fixtures/year_end.html
    python tools/check_scrape.py saved_page.html

Live fetches obey robots.txt, rate limits and the cache, like the bot does.
"""

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bingobot.scraping import HttpClient  # noqa: E402
from bingobot.scraping.pogo_news import parse_page  # noqa: E402
from bingobot.service import load_yaml  # noqa: E402
from bingobot.settings import Settings  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("target", help="URL or path to a saved HTML file")
parser.add_argument("--save", help="write the fetched HTML here (for use as a test fixture)")
args = parser.parse_args()

cfg = load_yaml(Path("config/sources.yaml") if Path("config/sources.yaml").exists() else Path("config/sources.example.yaml")).get("scraper", {})
if args.target.startswith("http"):
    settings = Settings.from_env(require_token=False)
    with tempfile.TemporaryDirectory() as tmp:
        html = HttpClient(settings.user_agent, Path(tmp)).get_text(args.target)
    if args.save:
        Path(args.save).write_text(html)
        print(f"saved {len(html)} bytes to {args.save}")
else:
    html = Path(args.target).read_text()

event = parse_page(html, args.target, cfg.get("year_end_markers", []), cfg.get("year_end_min_species", 8))
if event is None:
    sys.exit("No 'Featured Pokémon' section with Pokémon found. The page layout may differ from what the parser expects.")
print(f"{event.kind}: {event.title!r} ({event.year}-{event.month})")
print(f"dates: {', '.join(d.isoformat() for d in event.dates) or 'none found'}   header image: {event.hero_url or 'none'}")
for p in event.pokemon:
    flags = " ".join(f for f, on in (("bonus", p.bonus), ("shiny", p.shiny)) if on)
    print(f"  {p.name:<20} {p.day or '-':<9} {flags}")
if event.attacks:
    print("\nfeatured attacks:")
    for a in event.attacks:
        parent = f" ({a.parent_name}'s evolution)" if a.parent_name else ""
        print(f"  evolve {a.from_name}{parent} -> {a.to_name}: {a.category} attack {a.move}")
else:
    print("\nno featured attacks found")
