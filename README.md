# Community Day Bingo Bot

A small Discord bot that does one thing: give each member a **unique, repeatable bingo card image** for the current Pokémon GO
Community Day. Rewritten from the bingo feature of [Clembot](https://github.com/TrainingB/Clembot) (GPL-3.0, so this project is too).

* **Compact by default** (514×482, phone-friendly): your logo, the featured Pokémon in the header, and the 3×3 grid, with the
  squares tinted from the Pokémon's own colours (shiny colour on the centre and corners, normal colour on the others, as on the Ageo
  card). **Extended mode** (`/bingo card extended:true`) adds the badge, headline CPs and the CP-by-level table underneath, with the
  bonus block centred on the Lvl 35 text.
* **Header artwork from the news post:** for single-Pokémon days the post's own header image is cropped (between its logo and banner)
  and used as the header and blurred background, with the logo on the left, the normal and shiny sprites either side, and an
  optional evolution + charge-move box on the right, as in your workflow example.
* **Several featured Pokémon** (a form and its original, e.g. Sandshrew + Alolan Sandshrew): squares alternate between them, the
  header shows one on each side, and extended mode shows one CP column per distinct *stat profile* (forms with identical stats, like Vulpix and Alolan Vulpix, share one; no icons then). With two profiles each column gets an identifying icon: type icons (Diglett / Alolan Diglett), male/female icons (Indeedee) or the Pokémon artwork, per `extended.differentiation` in `config/squares.yaml` (`auto` picks the first that tells them apart). Events with more profiles than columns (e.g. the four Pumpkaboo sizes) show a line-up of each profile's CP instead of a table.
* **Year-end card:** 3 across × 4 down in portrait, one outlined Pokémon per square (name above, CP range on top). The news post's header
  image is shown **whole, full width and sharp at the very top** (a soft, darkened copy of it fills the background behind the grid).
  Directly under it, the logo sits between the **Day 1** (left) and **Day 2** (right) sprite clusters, with pills, like the December 2021
  card. Each member gets a seeded draw of 12 from the year's pool. Without a header image it falls back to the plain layout.
* **Size clues** are bare tags (XS / XL), with XXS / XXL as rare "chase" tags on the height clue only (shown in gold; odds in
  `config/squares.yaml`).
* **No square ever shows a CP below a level-6 Pokémon** (weather boosting starts at level 6).
* **Automatic theming:** the bot reads the official Pokémon GO news pages for the next Community Day's Pokémon and fetches their
  icons from a [UICONS](https://github.com/UIcons/UIcons) repository that an admin can choose.
* **Fresh base stats** from any Game Master JSON URL you list, with fallbacks.

Samples (placeholder sprites, since the dev sandbox had no network): `docs/samples/`. All text is Lato (`Lato-Regular.ttf`); the
♂/♀ symbols use DejaVu because Lato has no glyph for them.

## Quick start (self-hosted)

Runs on **Python 3.12** (`python3 --version`).

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # then fill in DISCORD_TOKEN and BINGO_CONTACT
python -m bingobot                                     # first run also creates your config/*.yaml (see below)
```

**Your config files.** The repository ships defaults as `config/*.example.yaml` (tracked in git). On first run the bot copies each one to
`config/<name>.yaml`, the live copy you edit (staff roles, announce channel, win-message wording, rules...). Those live files are
**git-ignored and never overwritten**, so pulling an update cannot clobber them. If an update adds an option your copy lacks, the bot
logs which one at start-up and uses the built-in default until you copy the block across from the example. To reset a file, delete it and
restart. (`BINGO_CONFIG_DIR` works too: examples are found in the project's own `config/` folder.)

**Why a virtual environment?** It is optional, but recommended. It keeps this bot's libraries (Pillow, discord.py, ...) separate from
the system Python, so they can't clash with other software. Recent Ubuntu/Debian releases also refuse system-wide `pip install`
(the "externally-managed-environment" error), so a venv is the simplest way. On Ubuntu you may first need
`sudo apt install python3-venv`. Alternatives: Docker, or `pipx`-style isolated tools; installing into the system Python is not advised.

1. Create an application at <https://discord.com/developers/applications>, add a **Bot**, copy its token into `.env`.
2. Invite it with the `bot` and `applications.commands` scopes and the permissions **Send Messages, Embed Links, Attach Files**.
   No privileged intents are needed.
3. The bot needs only a small always-on machine (a Raspberry Pi or spare PC is plenty). **GitHub Actions cannot host it**: bots hold a
   persistent connection, and Actions jobs are short-lived. Free cloud VM tiers exist; check their current terms yourself.


**Screenshot checking needs Tesseract** (the OCR engine) on the machine that runs the bot. Everything else works without it:

```bash
sudo apt install tesseract-ocr        # Ubuntu / Debian; macOS: brew install tesseract
```

Without it the bot says so in its log and `/bingo submit` explains that it isn't switched on.

**Running it permanently with PM2** (recommended, since the bot must always be on):

```bash
npm install -g pm2
pm2 start ecosystem.config.js        # uses .venv/bin/python -m bingobot from this folder
pm2 save && pm2 startup              # restart on reboot (run the command pm2 prints)
pm2 logs bingo-bot                   # set LOG_JSON=1 in .env for one JSON object per line
```

`ecosystem.config.js` points PM2 at the virtual environment's Python, so you don't need to activate it. Cron works too (`@reboot` plus a
watchdog), but PM2 restarts the bot if it exits. Scheduled jobs (stats and theme refreshes) run inside the bot, so no extra cron entries
are needed.

### Environment variables

| Variable | Purpose |
|---|---|
| `DISCORD_TOKEN` | Bot token (required) |
| `BINGO_CONTACT` | Email/URL placed in the scraper's User-Agent so site owners can reach you |
| `BINGO_USER_AGENT` | Full User-Agent override |
| `BINGO_SEED_SALT` | Change it to reshuffle every card for everyone |
| `BINGO_UICONS_URL` | Default Pokémon artwork repository (otherwise `config/sources.yaml`) |
| `BINGO_TYPE_UICONS_URL` | Default *type* icon repository, independent of the artwork one (otherwise `type_uicons` in `config/sources.yaml`; empty = bundled icons). Admins: `/bingoadmin typeicons` |
| `BINGO_DATA_DIR` / `BINGO_CONFIG_DIR` | Default `data` / `config` |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`; set `LOG_JSON=1` for one JSON object per line |
| `LOG_FILE` | Log file path (default `logs/bingo.log`; set it empty to log to the console only) |
| `LOG_MAX_MB`, `LOG_BACKUPS` | Size limit per log file (default 5 MB) and how many compressed old files to keep (default 5) |

## Commands

Every admin command lives under **`/bingoadmin`**, a separate top-level command that Discord hides from anyone without Manage Server (Discord can only set permissions on a top-level command, which is why it is not inside `/bingo`). A new theme is announced with a sample card, both by the scheduled job (set `announce_channel_id` in `config/jobs.yaml`) and by `/bingoadmin theme refresh` when it finds a new one.

| Command | Who | What |
|---|---|---|
| `/bingo info` | anyone | The event at a glance: theme, event days, when entries close, how it works, and (if you've joined) your checklist and what to do next |
| `/bingo join [extended]` | anyone | Opt in to the **current event only** and get your own card (`extended` adds the CP table section). Nothing carries over to later months |
| `/bingo card [member] [extended]` | joined members | Show your (or another member's) card again |
| `/bingo submit [image ... image5]` | joined members | The one command for evidence. Attach up to five screenshots, each either a Pokémon's page (tap *Appraise* so the caught date shows) or your Pokémon list; the bot works out which is which. The reply (private) is your checklist (✅ verified, ⏳ send your list, 🔎 with staff, ⬜ open) and exactly what is still needed. Run it with no image to see just that |
| `/bingo results [month]` | anyone | Current standings with 🥇🥈🥉 and 🏅 finishers; add a past month (`2026-12`) for that event's winners |
| `/bingoadmin square member number action` | staff | Staff's last word on one square, whatever the bot decided: **Verify** accepts it, **Reopen** undoes a verification or rejection so the player can resubmit (a card that was complete drops out of the standings). Needs the staff list, not only Manage Server; to let a staff role use it, allow that role for the command under Server Settings → Integrations |
| `/bingoadmin staff add / remove / list` | Manage Server | Choose the role(s) and/or individual people who can approve unsure screenshots, and see who they are |
| `/bingoadmin theme set pokemon:<names> [kind] [title] [evolution] [move] [move_type] [hero_url]` | Manage Server | Override the theme for this server, e.g. `Gible`, or `Sandshrew, Alolan Sandshrew`; the optional fields fill the hero header (evolution sprite, charge move box, news header image) |
| `/bingoadmin theme clear` | Manage Server | Back to the scraped theme |
| `/bingoadmin theme refresh` | Manage Server | Scrape the news pages now (manual trigger) |
| `/bingoadmin uicons url:<repo>` | Manage Server | Choose the icon repository: paste its root or the link to its `index.json`. The bot checks it and reports what it found |
| `/bingoadmin reroll member:<m>` | Manage Server | Give one member a new card for this event |
| `/bingoadmin stats-refresh` | Manage Server | Re-download base stats now |

`/bingoadmin uicons` accepts the repo root (`https://raw.githubusercontent.com/nileplumb/PkmnHomeIcons/master/UICONS`), the link to its
`index.json` (the same with `/index.json` on the end), or a `github.com/<owner>/<repo>/tree|blob/...` link.

## Pokémon data (WatWowMap masterfile)

The default data source is WatWowMap's raw masterfile,
`https://raw.githubusercontent.com/WatWowMap/Masterfile-Generator/refs/heads/master/master-latest-raw.json` (set in
`config/sources.yaml`, so it can be changed). It provides, per species **and per form**: name, Pokédex number, form id, types, base stats,
evolutions, and the quick / charged / elite move lists, plus every move's type. The bot:

* resolves what an article says ("Alolan Vulpix", "Zorua", "Mr. Mime") to a species and form by the masterfile's own names. A name with
  no form is the species' **default** form (a plain "Zorua" is never the Hisuian one). Nothing is hard-coded per Pokémon;
* takes **typing and stats per form** (Vulpix is Fire, Alolan Vulpix is Ice; Hisuian Zorua has its own stats), with one icon per type, two for
  dual types;
* uses the game's form id as the UICONS `_f` number, so no hand-kept mapping exists any more (`config/form_ids.json` and
  `tools/gen_form_ids.mjs` were removed);
* validates every download (it must parse, hold moves and types, have sane stats and not be much smaller than the data in use) before it
  replaces anything, keeps the last good copy if GitHub or the network is down, and detects the format automatically, so a Game Master
  URL listed as a backup source also works;
* ships a snapshot of the masterfile (`bingobot/stats/snapshot.json`), so a fresh install works offline with current data. Rebuild it with
  `python tools/build_snapshot.py master-latest-raw.json`.

**Data the masterfile doesn't have, and what supplies it:**
* **CP multipliers and gender ratios** come from `bingobot/stats/supplementary.json` (from a Game Master) and can be refreshed from the Game
  Master URL under `supplementary_sources`. Species newer than that Game Master (all of Gen 8 and 9, e.g. Lechonk) have **no gender
  data**: their gender squares use a 50/50 split unless you set `gender_overrides` in `config/squares.yaml`, and a genderless species among
  them would not be recognised as genderless.
* **Primary/secondary type order:** the masterfile lists dual types sorted by id (Charizard comes out as Flying, Fire), so the two type
  icons are shown in that order, not always primary-first. Both are always shown.
* Costume forms (event outfits) are not treated as separate forms.

## Events, featured attacks and card contents

Community Days **and Community Day Classics** are discovered from the news index (any `/news/communityday…` post whose slug carries a month and
year, full or abbreviated). The next event is chosen by its **actual event date**, not the announcement date: an event stays selected
through its own last day and the next one takes over the day after (so a Classic on 2 January hands over to a Community Day on 16 January
on 3 January, at the next 12-hourly refresh). Evolutions that offer a choice ("either an Armarouge that knows … or a Ceruledge that knows …") yield one featured attack each.

* **Finding posts:** the Community Day posts are discovered from the news index (`news_index_urls`), because their addresses vary
  (`community-day-december-2026`, `communityday-november-2026-pawniard`); guessing predictable addresses is only a fallback.
* **Reading a post:** the Pokémon (a bullet list on a roundup, a sentence such as "Pawniard will appear more frequently" on a normal month),
  the days, the header image, the event dates and the **Featured Attack(s)**: "Evolve X to get a Y that knows the Fast/Charged Attack Z".
* **Featured attacks:** Y (with its form: "Alolan Ninetales" is not "Ninetales") is looked up in the masterfile and linked to the featured
  Pokémon whose evolution line contains it; Z is looked up in the move table and its **type comes from the move's own definition**, never
  from the Pokémon's typing or the move's name (Kowtow Cleave is move 615, type 17, Dark, although Kingambit is Dark/Steel and Thievul's
  Icy Wind is Ice on a Dark Pokémon). Availability is checked in all four move lists, including the elite ones; a featured attack the
  masterfile does not list for that form is logged as a warning (this happens today for Alolan Ninetales' Chilling Water) but still
  resolves.
* **Where they show:** the evolved Pokémon, the attack name and its type icon appear on single-Pokémon cards with the header image (the
  box on the right) and as a chip under each side's sprite on multi-Pokémon days (Vulpix and Alolan Vulpix each show their own evolution
  and attack). The year-end roundup has no room for 14 attacks and does not show them.
* **Year-end squares:** each distinct Pokémon form appears at most once (Vulpix and Alolan Vulpix are separate entries). With more Pokémon than
  squares a random subset is drawn; with fewer, every Pokémon is used and the remaining squares become **shiny placeholders** (a sparkle
  square labelled "Shiny") at random positions. A placeholder is not a Pokémon, is not counted as one and, like the free square, needs no
  verification. The finished card is checked before rendering (no duplicates, nothing missing, the right number of placeholders) and an error is
  logged if anything is wrong. A monthly card is different by design: all its squares are CP ranges for the one featured Pokémon
  (or alternate between a form and its original).
* Event Pokémon the masterfile doesn't know are logged as errors and left off the card.

## UICONS standard

The bot follows the [UICONS standard](https://github.com/UIcons/UIcons) for the two folders it uses, `pokemon` and `type`:

* **The pointer** is the repo root or the link to its `index.json`. The index (folder → file list, nested folders and stray root entries
  tolerated) is fetched and cached for 6 hours, so the bot knows what exists without requesting missing files. If a repo has no usable
  index, the same candidates are probed one by one instead.
* **File names** follow `pokemon/<id>[_b][_e][_f{form}][_c][_g][_a][_s].png` in that order, and `type/<id>.png` (1 normal … 18 fairy).
* **Fallbacks**, applied in order: the shiny of the right form, then the standard icon of the right form, then the shiny of the base
  species, then the base species, and finally the **substitute `pokemon/0.png`** if the repo has nothing for that Pokémon. So a missing shiny
  shows the standard icon (and the squares keep a two-tone look using a darker tint), and a Pokémon the repo doesn't have yet shows the
  substitute doll rather than breaking the card.
* Missing type icons fall back to the bot's bundled set.
* `/bingoadmin uicons` (and `python tools/check_icons.py <link>`) report what a repo contains: Pokémon and shiny counts, type icons x/18, and
  whether `0.png` is present.

Not used by the bot (so not checked): the `gym`, `raid`, `invasion`, `pokestop`, `reward`, `weather` ... folders.

## How it works

```
bingobot/
  stats/     Game Master parsing/validation/cache, CP maths          (StatsProvider)
  scraping/  polite HTTP + news-page scraper + name resolver         (Scraper)
  imaging/   UICONS icon lookup + Pillow renderer                    (IconProvider, ImageGenerator)
  jobs/      scheduled refresh jobs
  bot/       slash commands (thin: calls service.py)
  cards.py   pure, seeded card generation        service.py   wiring (no Discord imports)
config/      *.example.yaml (tracked defaults)  ->  sources / squares / jobs / messages / community .yaml (yours, git-ignored)  form_ids.json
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

**Change the look.** Colours come from the sprites themselves; the logo is `bingobot/imaging/assets/logo.png`, the font is
`assets/fonts/Lato-Regular.ttf`, the type icons come from your UICONS repo (`<repo>/type/<n>.png`, 1 normal … 18 fairy) with the bundled `assets/type_icons/<n>.png` as a fallback
(run `python tools/check_icons.py` to see which ones the repo actually serves; the bot logs a warning if it has to fall back), and the extended mode's badge/icons
are `assets/icons/`. Options live under `imaging:` in `config/sources.yaml` (`silhouette_style`, `hero_top` / `hero_bottom` for the slice of
the news header, `mirror_right`, `year_end_hero_max_height`). A different layout needs its own geometry, so write a renderer
(`generate(card, assets, extended=False) -> bytes`), register it in `IMAGE_GENERATORS` (`bingobot/imaging/__init__.py`) and set
`imaging: {type: mine}`. Layout constants sit at the top of `pillow_renderer.py`.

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
130 tests, no network. Highlights: the CP maths reproduce all 35 values printed on the Gible card and Seedot's table on a legacy
sample board; every square on thousands of seeded cards respects the level-6 floor; HTTP behaviours (robots, backoff, cache,
size cap) are exercised with a fake session.

## Verification status (please read)

Verified here: stats parsing/validation/fallback, CP maths, card rules and seeding, HTTP behaviour (fake session), parser against
fixtures, rendering of both layouts (checked visually against your Gible card), service/job logic, and config wiring.

**Not verified here (no network or packages in the dev sandbox):**
* **The Discord layer** (`bingobot/bot/`) was only syntax-checked: `discord.py` wasn't installable. Expect to run it once and fix any small
  API slip.
* **Live downloads.** Nothing here has fetched from GitHub or pokemongo.com. The masterfile parser was run on the real
  `master-latest-raw.json`; the scraper was written against the real text and structure of the November (Pawniard) and December posts and
  the news index, but its fixtures are *reconstructions* of those pages, not raw HTML captures. Run
  `python tools/check_scrape.py <post url>` on the bot's machine to confirm what it sees (it lists the Pokémon, dates, header image and
  featured attacks), and `python tools/check_icons.py` for the icon repository.
* **UICONS** lookup was tested against your `PkmnHomeIcons` index.json, not the live repo.
* `ruff` wasn't available, so formatting hasn't been run.
* **Header artwork** was tested with the header from your workflow example, not a live download.

## Verification, staff review and results

**How a member gets verified.** Each square is a checklist item.
1. `/bingo join` opts the member in for the current event and shows their card.
2. For each Pokémon they send its page with `/bingo submit`. The bot reads the CP, the species (from the candy label and the
   "caught on" line, since Pokémon get renamed), the size badge (XXL/XXS), the gender icon and, if the appraisal is open, the caught
   date, and finds a square it fits. It then waits for the group image.
3. `/bingo submit` with the Pokémon list too. A square is verified when the same CP appears there, which stops a Pokémon being
   levelled up after the fact, **and** its catch date was read on the Pokémon's page inside the event. If that date couldn't be read, the
   blue same-day glow can stand in for it; with neither, staff decide.
   **The list alone can also confirm plain squares** (no gender/size clue), on an event day: a cell counts when it has the blue same-day
   halo, isn't shiny, its CP is in the square's range, and the name under the sprite is still the species. Renamed Pokémon, shinies,
   clue squares and regional forms still need the Pokémon's own page. The reply says what the list confirmed and what is still needed.
   **Safety nets:** the reply to `/bingo submit` has an *Ask staff to check my card* button (it re-posts the screenshots and pings
   staff), and staff can verify or reopen any square with `/bingoadmin square`. The glow is only a bonus: a missing one never blocks anything
   (multi-day events never have it, and dark sprites can hide it), and a shiny's cyan sprite is never mistaken for it.
   A weekend event can use one group image per day. Entries stay open until the end of the event's last day in the community's
   `timezone` (set it in `config/community.yaml`, e.g. `Europe/London`; empty uses the computer's own time). A later submission goes to
   staff instead of being turned away.

**Dates.** The game prints the catch date in the player's own format. If the day is above 12 (13/12/2026) the format is certain and is
remembered for that player's later screenshots. An ambiguous one (04/12) passes alone only if *both* readings are event days; otherwise
staff decide. Where the game shows a place ("around Stoke-On-Trent") it is **not** used: it is missing on traded Pokémon, hidden by
some spoofers, and changes across a street, so it never affects a result.

**What the bot decides alone.** It rejects only when it is sure (a different Pokémon, caught on a non-event day, a CP clearly outside
every range). Anything unreadable or borderline (a CP one digit off, a size badge it can't read, a catch date that can't be read when the glow is also missing,
a Pokémon that isn't in the list with the same CP) goes to **staff**: the screenshot is re-posted with Approve / Reject buttons, and the image is
removed from Discord the moment someone decides. If it can't tell what a screenshot is at all, it simply asks for a clearer one.

**Staff.** An admin runs `/bingoadmin staff add` and picks a role or a single person: no IDs needed. IDs can also be pasted into
`config/community.yaml`. Members with Manage Server can always approve.

**Winners.** A card is complete when all its squares are verified; its time is the **submission time of the last piece of evidence**
(not when staff clicked), so slow approvals don't cost anyone their place. Equal timestamps share a rank (a draw: 1st, 1st, 3rd).
Standings use 🥇 🥈 🥉 and 🏅 for finishers. When a new event starts, the old event's final table is archived for `/bingo results month:`.

**Privacy and clean-up.**
* Screenshots are read **in memory** and never saved by the bot. Tesseract's temporary files go to `data/tmp` and are removed after each
  read; a cleanup job also sweeps anything older than 10 minutes.
* The only copy is the one re-posted for staff, removed on decision; the message itself is deleted a week after the event.
* Checklists and review records are deleted `retention_days` (default 7) after the event ends. Archived winners are kept.
* Logs rotate at `LOG_MAX_MB`, are compressed (`bingo.log.1.gz` ...) and only `LOG_BACKUPS` are kept.
* The bot only ever deletes its own messages, so it does not need the Manage Messages permission, and it never needs the message-content intent.

**What works well and what doesn't (tested on 41 screenshots across an iPhone 17, 14 Pro, 11 and 7, plus the original four).** The
caught date, species and CP read on all of them: the CP is read digit by digit from a white-text mask (so it survives yellow, teal and
purple backgrounds, the Lucky background, and four-digit CPs), and both male and female icons are recognised on every phone. The group
list reads exactly nine for nine, tells shiny entries (sparkle icon) from same-day glow, and ignores the sort button under the list.
Where the evidence is weak the bot says "unsure" instead of guessing. Known limits:
* **Size badges** are teal normally and **gold** when it's the player's personal record for that species (TALLEST / SHORTEST is shown
  under the height); both read the same. Under the appraisal overlay the pill is dimmed. If it can't be read cleanly the answer is
  "unknown" and staff decide; the bot never guesses between XL and XXL.
* **Genderless species** (Klink, Magnemite...) show no gender icon. That is read as "no gender", never as a failure, and can't satisfy a
  ♂/♀ clue.
* The **same-day glow** is measured as a soft cyan halo around the sprite (the extra cyan 25-90 px out compared with the plain page), so it
  works on dark and pale sprites alike: 9 of 9 on a same-day grid, none on any older grid (weakest real halo 5.0, strongest false one
  2.0). A half-cut bottom row has no plain page to compare with, so it is left undecided rather than guessed.
* The appraisal **stars and bars animate** and differ between captures of the same Pokémon, so they are never used.
* A **traded** Pokémon shows its original catch date and nothing on its page marks it as traded.
* XL/XS clues: it is not known whether the game shows a badge for those, so a missing badge is sent to staff rather than rejected.
* The date format on the appraisal depends on the phone ("04/12/2026" could be 4 December or 12 April); both readings are accepted.
* Reading was tuned on four screenshots from one phone. More samples (other phones, languages, light/dark mode) will improve it.

## Licence and trademarks
GPL-3.0 (see `LICENSE`), as required by the Clembot code this derives from. Pokémon and Pokémon GO artwork, logos and names belong
to their owners; the logo, type icons and fonts are the files you supplied (Lato is under the SIL Open Font License). The badge and small icons in extended
mode were cut from your earlier generic template.
