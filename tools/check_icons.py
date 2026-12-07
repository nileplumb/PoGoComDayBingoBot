"""Check which icons a UICONS repository actually serves, and whether the bot will use it or fall back.

    python tools/check_icons.py                      # the default repo from config/sources.yaml
    python tools/check_icons.py https://raw.githubusercontent.com/nileplumb/PkmnShuffleMap/master/UICONS

Looks for pokemon/25.png, pokemon/25_s.png and type/1.png ... type/18.png (1 normal, 2 fighting, ... 18 fairy).
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bingobot.imaging.icons import normalise_uicons_base  # noqa: E402
from bingobot.scraping import HttpClient, HttpError, NotFoundError  # noqa: E402
from bingobot.service import load_yaml  # noqa: E402
from bingobot.settings import Settings  # noqa: E402

TYPES = ["normal", "fighting", "flying", "poison", "ground", "rock", "bug", "ghost", "steel",
         "fire", "water", "grass", "electric", "psychic", "ice", "dragon", "dark", "fairy"]

base = sys.argv[1] if len(sys.argv) > 1 else load_yaml(Path("config/sources.yaml")).get("uicons", {}).get("default_url")
if not base:
    sys.exit("No UICONS URL given and none in config/sources.yaml")
base = normalise_uicons_base(base)
settings = Settings.from_env(require_token=False)
print(f"Checking {base}\n")
missing_types = 0
with tempfile.TemporaryDirectory() as tmp:
    http = HttpClient(settings.user_agent, Path(tmp), min_interval_s=0.2, ttl_s=0)
    checks = [("pokemon/25.png", "Pikachu"), ("pokemon/25_s.png", "shiny Pikachu")]
    checks += [(f"type/{i}.png", f"type {i} ({name})") for i, name in enumerate(TYPES, start=1)]
    for path, label in checks:
        try:
            body = http.get_bytes(f"{base}/{path}", cache=False, respect_robots=False, max_bytes=2 * 1024 * 1024)
            print(f"  ok       {path:<18} {label} ({len(body.data) // 1024} KB)")
        except NotFoundError:
            print(f"  MISSING  {path:<18} {label}")
            missing_types += path.startswith("type/")
        except HttpError as error:
            print(f"  ERROR    {path:<18} {label}: {error}")
            missing_types += path.startswith("type/")
print()
if missing_types == 0:
    print("All 18 type icons come from this repo.")
else:
    print(f"{missing_types} type icon(s) are not available here; the bot will use its bundled icons for those (and log a warning).")
