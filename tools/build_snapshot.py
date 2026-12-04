"""Build bingobot/stats/snapshot.json from a Game Master JSON file.

    python tools/build_snapshot.py path/to/game_master.json
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bingobot.stats.gamemaster import parse_game_master, validate  # noqa: E402

source = Path(sys.argv[1])
stats = parse_game_master(json.loads(source.read_text()), source=f"bundled:{source.name}")
validate(stats, 400)
out = Path(__file__).resolve().parent.parent / "bingobot" / "stats" / "snapshot.json"
out.write_text(json.dumps(stats.to_json(), separators=(",", ":")))
print(f"{len(stats.species)} species, {len(stats.cp_multipliers)} multipliers -> {out} ({out.stat().st_size} bytes)")
