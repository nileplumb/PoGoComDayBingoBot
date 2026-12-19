# Changelog

## The Pokémon list can confirm plain squares; staff safety nets

- **Group-first verification.** `/bingo submit` with the Pokémon list now confirms plain squares by itself on an event day: the cell has the
  same-day halo, isn't shiny, its CP is in range, and the name under the sprite is still the species. Gender/size-clue squares, shinies,
  renamed Pokémon and regional forms still ask for the Pokémon's own page, and the reply says exactly which and why.
- **Much better glow detection.** The halo is measured as extra cyan in rings around the sprite instead of counting cyan pixels: 9 of 9 on
  a same-day grid (it missed the dark Gastly and Duskull before), 12 of 12 fully visible on an Android list (it found 5 before), and none on
  any of the 36 cells of older grids. Shinies are excluded by their sparkle icon.
- **Names under the sprites are read** from the list (a nickname just won't match).
- **Staff safety nets.** The submit reply has *Ask staff to check my card* (re-posts the screenshots, pings staff). `/bingoadmin square`
  lets staff verify or reopen any square, even one the bot verified; reopening takes a completed card out of the standings and settles any
  open review for that square so old Approve/Reject buttons can't undo it.
- Reading a list now takes a little longer (one extra read per cell for its name).

## Simpler commands: ten player commands down to five

Players now have `/bingo info`, `join`, `card`, `submit` and `results`. Nothing about verification changed.

- **`/bingo submit`** replaces `submit pokemon`, `submit group` and `progress`. Attach up to five screenshots, each a Pokémon's page or the
  Pokémon list; the bot works out which is which. The private reply is your checklist plus what is still needed ("send your Pokémon list to
  confirm square 1, 3", "still to do: square 2, send its page"). With no image it just shows that.
- **`/bingo info`** replaces `theme show` and `win`: theme, event days, when entries close, how it works, and your own progress.
- **`/bingo join extended:true`** gives the CP table straight away.
- **`/bingo results [month]`** also covers the old `winners` (add a month like `2026-12`).
- **`staff list`** moved to `/bingoadmin staff list`, next to add and remove.
- `/bingo win` is gone: it only posted your card, which looked like the start of a claim. Winning happens automatically when the last square
  verifies. `config/messages.yaml` now uses `info_howto` (the old `win_guidelines` entry is simply unused; leaving it in is harmless).
- Discord caches command lists, so players may take a short while (or a restart of Discord) to see the new set.

## Size badges, Android, long lists

Tested on a Xiaomi 17T Pro (Android, 1280x2772) and re-checked against all earlier phones: 8 of 9 size badges read correctly, the ninth
(a dimmed Charizard) is "unknown" for staff, and none of 43 screenshots without a badge got a false one.

- **Size pills (XS/XXS/XL/XXL) were being missed on Android and under the appraisal overlay, and a miss counted as "no badge", which
  rejects a real XXL.** The old colour test needed a strongly saturated pill; the normal pill is a pale teal and is dimmed to grey-teal
  by the overlay. The pill is now found by hue and by shape (a compact bubble about 3-9% of the screen width, so the wide blue Great /
  Ultra / Remote Trade pills can't pass for it), and its letters are judged one at a time (X and L by shape, S with OCR agreeing)
  instead of OCR-ing the word, which dropped or merged the X's. A pill that is only partly visible is now "unknown" (staff), never "no badge".
- **Gold personal-record badges** (gold pill, TALLEST / SHORTEST under the height) read exactly like teal ones; `tag_record` notes which
  style it was. It is informational: an XXL is an XXL either way.
- **Species from the candy line** now falls back to a targeted read of that band when the whole-page pass misses it (a nickname such as
  "xxl" or a tag called Xxl is never used as the species).
- Handles lightning/battle effects across the CP, item pop-ups, a traded Pokémon from abroad, and a long scrolled list with a half-visible
  last row.

## Verification: other phones, multi-day events, genderless species

Tested against 41 real screenshots (iPhone 17 / 14 Pro / 11 / 7) with ground truth: page CP 16/27 -> 41/41 (no confident errors), gender
38/38, dates 41/41, group lists exact on all five phones.

- **CP on a Pokémon's page** is found from the white digits (size scales with screen width), split into single digits and voted on. Fixes
  the iPhone 7 (digits sat lower than the old crop), the white corner circle read as an extra digit (685 -> 6855), `5` read as `9`, and
  4-digit CPs on pale backgrounds. The group list uses the same digit-by-digit read when the quick read isn't clear.
- **Gender**: the female icon template was added; the search area is anchored by screen *width* (fixes the iPhone 7 missing ♂). Species
  with no gender show no icon: that is now "no gender", not an unreadable screenshot, and never satisfies a ♂/♀ clue.
- **Group image**: a square is verified by the same CP plus a catch date read inside the event. The blue same-day glow is a bonus only
  (never required, never counted on a shiny, whose cyan sprite used to trigger it). Shiny cells are detected from the sparkle icon.
- **Dates**: an ambiguous date (04/12) now needs both readings to be event days; a day above 12 proves the player's format, which is
  remembered for their later screenshots.
- **Closing time**: entries close at the end of the event's last listed day in the community's own `timezone` (new option in
  `community.yaml`; empty = the host's local time). Late submissions go to staff, never auto-rejected. Nothing is fixed to one zone.
- The place line on the page ("around ...") is deliberately not used: it is missing on traded Pokémon and unreliable near borders.

## Audit fixes

- **Chilling Water / Alolan Ninetales**: the masterfile parse was correct (form 58 carries elite move 488); the bug was the move *name* lookup, which
  stripped "+" so "Chilling Water" and the Mega move "Chilling Water+" (509) collided and the later id won. Names now keep "+", and
  `move_named` disambiguates shared names by fast/charged and by what the form can learn.
- **Events**: Community Day Classic posts (`communitydayclassic-…-jan-2027`, abbreviated months) are discovered; the next event is chosen by its
  actual event date (two events in one month no longer tie); `Theme.event_type` records classic vs regular.
- **Attacks**: parses "from the beginning of the event until …" time windows and branching evolutions ("either an A … or a B …").
- **Extended CP table**: one column per distinct stat profile; configurable identification (`extended:` in `config/squares.yaml`); line-up
  fallback when there are more profiles than columns. Replaces the per-featured-form columns (identical Vulpix columns, silent drop of a 3rd/4th).
- **Type icons** have their own source, cache and fallback (`type_uicons`, `/bingo typeicons`, `BINGO_TYPE_UICONS_URL`).
- **Admin split**: every admin command moved to a separate top-level `/bingoadmin` group (hidden by Discord from anyone without Manage Server);
  `/bingo` keeps the member commands, `theme show` and `staff list`.
- **Sample card with theme announcements**: the scheduled job and `/bingoadmin theme refresh` post the new theme with a sample card (text-only if the card fails).
- **Extended column icons only where stats differ**: a single profile shows none, and with two profiles each column shows only the type(s) that
  set it apart (Alolan Diglett: Steel).
- **Config files**: defaults are now `config/*.example.yaml` (tracked); `config/*.yaml` are git-ignored and created from them on first run, never
  overwritten, with a start-up note listing options an update added that your copy lacks. `messages.example.yaml` now describes the screenshot flow
  (no collage apps).
- Test masterfile fixture refreshed to the supplied `master-latest-raw.json`.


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
- **Size clues are bare tags** (`XS`, `XL`), with no "Height ="/"Weight =" wording. **XXS / XXL "chase" tags** can only appear on the
  height clue (they only apply to height in the game), about 10% of height clues by default, drawn in gold. Odds are `size_weights` in
  `config/squares.yaml`. Because the size roll changed, seeded cards differ from earlier builds of this project.
- **Uniform square text** (`CP: 116-122`), centred, with a dark outline for legibility on the lighter generic template.
- **Year-end layout is new:** 3 across by 4 down, one Pokémon per square with its name above, drawn from the scraped pool per user.
  (Clembot's December cards used a fixed 3×3 with a hand-drawn template.)

### Branding
- Removed the "Bingo by ClemBot" credit, the Clembot robot icon and the "Design NPlumb" line from the template footer, so no card carries them.
- The blank footer bar was then removed as well. Cards now end 6px below the CP table (5px clear, plus the tail of the "y" in
  "Get Bonus Candy"), in the template's own background tones, which matches the table's ~5px side margins. Card size is now
  514×816. The year-end card's generated gradient simply ends at the same height.

### Design update (from the supplied PSDs and workflow example)
- **Lato** for all text; the supplied **logo**; **type icons** (18). `Helvetica-Bold.ttf` and the old baked `bingo.png` template are gone.
- **Compact cards by default** (everything under the squares removed). **Extended mode** regenerates the CP section: stripes and
  highlights tinted from the Pokémon's colours, and the "Mega Evolve / Same Typing / Get Bonus Candy" block re-centred on the Lvl 35 text.
- **Squares tinted from the sprites** (shiny colour on even squares and the centre, normal colour on odd ones).
- **Multi-Pokémon days:** squares alternate between the featured Pokémon; two CP columns with type icons in extended mode.
- **Year-end header:** Day 1 / Day 2 sprite clusters with pills; outline art in the squares; the title block under the grid was removed.
- **Hero header** from the news post, with optional evolution + charge-move box (theme fields).
- PM2 config (`ecosystem.config.js`).

### Verification, opt-in and results
- **Opt-in:** `/bingo join` gives a card for the current event only; nothing carries over to later months.
- **Screenshot verification (OCR):** a per-square checklist: Pokémon page (CP, species, XXL/XXS badge, gender, caught date) then group image
  (same CP + blue same-day glow). Conservative: sure rejections only; anything doubtful goes to staff.
- **Staff review** with persistent Approve/Reject buttons; staff set by role or individual person (`/bingo staff`) or in `config/community.yaml`.
- **Results:** completion time = last evidence submission; equal timestamps draw; 🥇🥈🥉🏅; per-event archive and `/bingo winners`.
- **Clean-up:** screenshots handled in memory; temp files swept; review messages deleted a week after the event; event data purged after
  `retention_days`; logs rotate with a size limit and are gzip-compressed.
- Gender squares use the supplied round icons; the roundup card shows the blog header whole and sharp at the top (with a soft copy as the backdrop); type icons come from the UICONS repo
  (`type/1.png`...`18.png`) with the bundled set as a fallback; dual-day extended mode re-centres the bonus block.

### WatWowMap masterfile, forms, featured attacks and card fixes
- **Default data source is WatWowMap's raw masterfile** (species, forms, per-form types and stats, evolutions, moves). Validation, caching and
  last-known-good retention kept; the bundled snapshot is now the masterfile; the Game Master is a backup and supplies CP multipliers and gender.
- **Fixed the December card:** seven Gen 8/9 Pokémon were missing because the bundled data was the 2020 Game Master; duplicates came from topping up
  a short pool with random picks *with replacement*. Now each form appears once, shortfalls become random **shiny placeholders**, and the card is
  validated before rendering.
- **Forms:** Vulpix and Alolan Vulpix resolve to their own typing, stats, evolutions and UICONS ids (`_f55` / `_f56`, falling back to the base
  image); plain names mean the default form (Zorua is `570`, not Hisuian). `config/form_ids.json` and `tools/gen_form_ids.mjs` are gone.
- **Featured attacks** are scraped, linked to the evolution line and typed from the masterfile's move definition; shown with their type icon.
- **Scraper:** reads prose "Featured Pokémon" pages, event dates from the article, and finds posts through the news index.
- Per-form type icons (two for dual types) in extended mode; header clusters no longer collide with the Day pills.
- Python 3.12 target.

### UICONS standard
- Reads the repo's `index.json` (the pointer can be the root or the `index.json` link); existence is checked locally instead of probing.
- Standard flag order and fallbacks: shiny form -> plain form -> shiny base -> base -> `pokemon/0.png` substitute; missing type icons fall back to bundled.
- `/bingo uicons` and `tools/check_icons.py` report what the repo contains. Tested against the Pokémon Home style repo's real index.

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
