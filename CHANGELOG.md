# Changelog

## 0.1.0: bingo-only rewrite of Clembot

### Removed (and why)
Clembot (a Meowth fork) is a general Pokémon GO community bot. Only its Community Day bingo feature was kept.

- **All other features**: raid reports and party coordination, wild reports, trades, drafts, nest reporting, and the rest of the
  bot framework (profiles, guild/channel configuration, custom command decorators, help system). Not needed for bingo.
- **Postgres database layer and `guild_profile`/config cache.** Cards are now seeded from (server, event, user), so nothing has to be stored to reproduce a card.
- **The "repo channel"** that hosted every generated PNG just to obtain a permanent URL. Cards are attached to the reply.
- **~45 hand-made per-Pokémon template PNGs.** Replaced by one generic `bingo.png` plus UICONS sprites, so no monthly art work.
- **The bundled 2020 Game Master (4.6 MB) and the all-species sprite folder.** Replaced by a configurable stats source and UICONS.
- **Prefix commands** (`!bingo ...`) in favour of slash commands, and **hardcoded gender lists**, now read from the Game Master.
- Dead code and leftovers: a `.backup` copy of the entry point, unused test code, a committed sample board, goo.gl links in the
  submission text (that shortener is discontinued).

### Intentional behaviour changes
- **Minimum CP is a level-6 Pokémon** (weather boosting). The old generator could draw levels as low as 2.
- **Per-user cards are deterministic** (seeded) instead of random-and-stored. Admins can re-roll one member's card.
- **Gender squares follow Game Master ratios** instead of fixed lists; genderless species get no gender clue.
- **Uniform square text** (`CP: 116-122`), centred, with a dark outline for legibility on the lighter generic template.
- **Year-end layout is new:** 3 across by 4 down, one Pokémon per square with its name above, drawn from the scraped pool per user.
  (Clembot's December cards used a fixed 3×3 with a hand-drawn template.)

### Branding
- Removed the "Bingo by ClemBot" credit, the Clembot robot icon and the "Design NPlumb" line from the template footer, so no card carries them.
- The blank footer bar was then removed as well. Cards now end 6px below the CP table (5px clear, plus the tail of the "y" in
  "Get Bonus Candy"), in the template's own background tones, which matches the table's ~5px side margins. Card size is now
  514×816. The year-end card's generated gradient simply ends at the same height.

### Added
Stats from any Game Master URL (ordered fallbacks, validation, cache, bundled snapshot); news-page scraper with robots.txt, rate
limiting, retries and caching; UICONS icon lookup (admin-configurable); scheduled refresh jobs; admin theme override.

## Suggestions (not built, on purpose)
- Pre-built `Dockerfile` / `systemd` unit for easy self-hosting.
- GitHub Actions CI running the test suite (and a monthly Action that commits a scraped `theme.json`, if you ever host the bot elsewhere).
- Read UICONS `index.json` to avoid probing for missing icons.
- Optional "bingo progress" tracking per member (needs a database again).
- Locale support for non-English news pages.
- Gible-style "bonus" art (candy / evolution items) as per-event overlay images.
- Support for Community Day Classic or other multi-Pokémon monthly events as their own layout.
