"""Build bingobot/stats/snapshot.json (the offline fallback) from a WatWowMap masterfile or a Game Master file.

    python tools/build_snapshot.py path/to/master-latest-raw.json

The result is the same normalised data the bot caches after a download (with CP multipliers and gender ratios merged in from
bingobot/stats/supplementary.json), so a fresh install works with no network.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bingobot.stats.gamemaster import parse_game_master, validate  # noqa: E402
from bingobot.stats.masterfile import is_masterfile, parse_masterfile  # noqa: E402
from bingobot.stats.supplementary import Supplementary, apply  # noqa: E402

source = Path(sys.argv[1])
raw = json.loads(source.read_text())
here = Path(__file__).resolve().parent.parent / "bingobot" / "stats"
if is_masterfile(raw):
    stats = apply(parse_masterfile(raw, source=f"bundled:{source.name}"), Supplementary.load(here / "supplementary.json"))
    validate(stats, 400, require_moves=True)
else:
    stats = parse_game_master(raw, source=f"bundled:{source.name}")
    validate(stats, 400)
out = here / "snapshot.json"
out.write_text(json.dumps(stats.to_json(), separators=(",", ":")))
print(f"{len(stats.species)} forms ({len({s.dex for s in stats.species.values()})} species), {len(stats.moves)} moves -> {out} ({out.stat().st_size // 1024} KB)")
