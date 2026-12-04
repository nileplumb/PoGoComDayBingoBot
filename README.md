# Community Day Bingo Bot

A small Discord bot that does one thing: give each member a **unique, repeatable bingo card image** for the current Pokémon GO
Community Day. Rewritten from the bingo feature of [Clembot](https://github.com/TrainingB/Clembot) (GPL-3.0, so this project is too).

* **Monthly card:** the generic `bingo.png` template, normal and shiny sprites in the header, a faint outline in the free
  square, 8 CP-range squares (some with weight/height/gender clues), and a computed CP-by-level table.
* **Year-end card:** 3 across × 4 down, one Pokémon per square (name above, faint silhouette behind, CP range on top). Each member
  gets a seeded draw from the year's Community Day Pokémon.
* **No square ever shows a CP below a level-6 Pokémon** (weather boosting starts at level 6).
* **Automatic theming:** the bot reads the official Pokémon GO news pages for the next Community Day's Pokémon and fetches their
  icons from a [UICONS](https://github.com/UIcons/UIcons) repository that an admin can choose.
* **Fresh base stats** from any Game Master JSON URL you list, with fallbacks.

Samples (placeholder sprites, since the dev sandbox had no network): `docs/samples/`.

## Quick start (self-hosted)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # then fill in DISCORD_TOKEN and BINGO_CONTACT
python -m bingobot
```

1. Create an application at <https://discord.com/developers/applications>, add a **Bot**, copy its token into `.env`.
2. Invite it with the `bot` and `applications.commands` scopes and the permissions **Send Messages, Embed Links, Attach Files**.
   No privileged intents are needed.
3. The bot needs only a small always-on machine (a Raspberry Pi or spare PC is plenty). **GitHub Actions cannot host it**: bots hold a
   persistent connection, and Actions jobs are short-lived. Free cloud VM tiers exist; check their current terms yourself.

### Environment variables

| Variable | Purpose |
|---|---|
| `DISCORD_TOKEN` | Bot token (required) |
| `BINGO_CONTACT` | Email/URL placed in the scraper's User-Agent so site owners can reach you |
| `BINGO_USER_AGENT` | Full User-Agent override |
| `BINGO_SEED_SALT` | Change it to reshuffle every card for everyone |
| `BINGO_UICONS_URL` | Default icon repository (otherwise `config/sources.yaml`) |
| `BINGO_DATA_DIR` / `BINGO_CONFIG_DIR` | Default `data` / `config` |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`; set `LOG_JSON=1` for one JSON object per line |

## Commands

| Command | Who | What |
|---|---|---|
| `/bingo card [member]` | anyone | Show your (or another member's) card |
| `/bingo win` | anyone | Post your card with the submission guidelines (`config/messages.yaml`) |
| `/bingo theme show` | anyone | Current theme |
| `/bingo theme set pokemon:<names> [kind] [title]` | Manage Server | Override the theme for this server, e.g. `Gible` or `Alolan Vulpix, Piplup` |
| `/bingo theme clear` | Manage Server | Back to the scraped theme |
| `/bingo theme refresh` | Manage Server | Scrape the news pages now (manual trigger) |
| `/bingo uicons url:<repo>` | Manage Server | Choose the icon repository (checks it contains `pokemon/25.png`) |
| `/bingo reroll member:<m>` | Manage Server | Give one member a new card for this event |
| `/bingo stats-refresh` | Manage Server | Re-download base stats now |

`/bingo uicons` accepts the raw folder (`https://raw.githubusercontent.com/nileplumb/PkmnShuffleMap/master/UICONS`), the same with
`/pokemon` on the end, or a `github.com/<owner>/<repo>/tree/<branch>/<path>` URL.

## How it works

```
bingobot/
  stats/     Game Master parsing/validation/cache, CP maths          (StatsProvider)
  scraping/  polite HTTP + news-page scraper + name resolver         (Scraper)
  imaging/   UICONS icon lookup + Pillow renderer                    (IconProvider, ImageGenerator)
  jobs/      scheduled refresh jobs
  bot/       slash commands (thin: calls service.py)
  cards.py   pure, seeded card generation        service.py   wiring (no Discord imports)
config/      sources.yaml  squares.yaml  jobs.yaml  messages.yaml  form_ids.json
```

* **Cards** are seeded from `(salt, server, event, user, re-roll count)`, so the same member always gets the same card for an event
  and nothing needs storing. State kept: the scraped theme, per-server overrides, re-roll counters (`data/state.json`).
* **Rules** (levels, spreads, clue squares, the level-6 floor) live in `config/squares.yaml`.
* **Scraper safety:** obeys `robots.txt` (unreachable robots.txt means *no* scraping), spaces requests per host, retries with
  backoff, caches pages (6 h) and 404s, and sends your contact in the User-Agent. A scheduled job failing is logged and retried; it
  never stops the bot.
* **Forms** (e.g. Alolan Vulpix) need a numeric form id for the icon filename (`37_f<id>.png`). `config/form_ids.json` maps
  Game Master form names to ids; generate it with `node tools/gen_form_ids.mjs` (uses `@na-ji/pogo-protos`). Without it, the base
  species icon is used and a warning is logged.

## Extending (one worked example each)

**Add a stats source.** Any URL serving a Game Master JSON, in `config/sources.yaml` (tried in order; first valid one wins):

```yaml
stats_sources:
  - {name: pokeminers, url: https://raw.githubusercontent.com/PokeMiners/game_masters/master/latest/latest.json}
  - {name: my-backup,  url: https://example.org/game_master.json}
```

**Add a scraper.** Implement `fetch() -> list[ScrapedEvent]` and register it:

```python
# bingobot/scraping/other_site.py
from .base import ScrapedEvent, ScrapedPokemon

class OtherSiteScraper:
    def __init__(self, http, config): self.http, self.config = http, config
    def fetch(self):
        html = self.http.get_text(self.config["url"])        # robots.txt, rate limit, retries, cache included
        return [ScrapedEvent("Some Day", self.config["url"], "monthly", [ScrapedPokemon("Gible")], 2027, 1)]
```
```python
# bingobot/__main__.py:  SCRAPERS = {"pogo_news": PogoNewsScraper, "other_site": OtherSiteScraper}
```
```yaml
# config/sources.yaml
scraper: {type: other_site, url: "https://example.org/events"}
```
Check a page's parse with `python tools/check_scrape.py <url>`.

**Add an image template / renderer.** A different artwork with the *same* 514×816 layout: drop the PNG in and set
`imaging: {type: pillow, template: path/to/art.png}`. A different layout needs its own geometry, so write a renderer
(`generate(card, assets) -> bytes`) and register it in `IMAGE_GENERATORS` (`bingobot/imaging/__init__.py`), then
`imaging: {type: mine}`. Measured pixel positions for the stock layout are constants at the top of `pillow_renderer.py`.

**Add a scheduled job.** Declare it in `config/jobs.yaml`, for example announce a sample card whenever the theme changes:

```yaml
jobs:
  - {name: refresh-theme, kind: refresh_theme, every_hours: 12, announce_channel_id: 123456789012345678}
```
A new *kind* is a few lines in `JobRunner.run_once` (`bingobot/jobs/runner.py`).

## Tests

```bash
python -m unittest discover -s tests
```
82 tests, no network. Highlights: the CP maths reproduce all 35 values printed on the Gible card and Seedot's table on a legacy
sample board; every square on thousands of seeded cards respects the level-6 floor; HTTP behaviours (robots, backoff, cache,
size cap) are exercised with a fake session.

## Verification status (please read)

Verified here: stats parsing/validation/fallback, CP maths, card rules and seeding, HTTP behaviour (fake session), parser against
fixtures, rendering of both layouts (checked visually against your Gible card), service/job logic, and config wiring.

**Not verified here (no network or packages in the dev sandbox):**
* **The Discord layer** (`bingobot/bot/`) was only syntax-checked: `discord.py` wasn't installable. Expect to run it once and fix any small
  API slip.
* **Live scraping.** `tests/fixtures/year_end.html` is *reconstructed* from the page's structure, not a raw capture. Run
  `python tools/check_scrape.py https://pokemongo.com/news/community-day-december-2026 --save tests/fixtures/year_end.html` first.
  The monthly page layout is the least certain part; `/bingo theme set` is the fallback.
* **The PokeMiners URL** in `sources.yaml` is my best guess at its layout; check it, and that it is still being updated.
* **UICONS form filenames** (`_f<id>`) and `tools/gen_form_ids.mjs` follow my understanding of the standard and the package; unrun.
* **Stale snapshot:** the bundled stats are from July 2020 (up to dex #865). Newer species (e.g. Lechonk, Frigibax) get no CP data until
  a stats source succeeds. Such Pokémon are reported as "no stats yet" and left out of cards.
* `ruff` wasn't available, so formatting hasn't been run.
* `Helvetica-Bold.ttf` ships in the original Clembot repo; confirm you are happy with its licence, or swap in a free font.

## Licence and trademarks
GPL-3.0 (see `LICENSE`), as required by the Clembot code this derives from. Pokémon and Pokémon GO artwork, logos and names belong
to their owners; the header artwork in `bingo.png` is from your existing templates (the footer credit lines and the Clembot mascot have been removed from it).
