"""See how a UICONS repository will behave with the bot: what it contains and which fallbacks would apply.

    python tools/check_icons.py                                    # the default repo from config/sources.yaml
    python tools/check_icons.py https://raw.githubusercontent.com/nileplumb/PkmnHomeIcons/master/UICONS/index.json

Accepts the repo root or the link to its index.json. Needs network access.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bingobot.imaging.icons import UiconsProvider, normalise_uicons_base  # noqa: E402
from bingobot.models import PokemonRef  # noqa: E402
from bingobot.scraping import HttpClient  # noqa: E402
from bingobot.service import load_yaml  # noqa: E402
from bingobot.settings import Settings  # noqa: E402

SAMPLES = [  # (label, dex, form id, shiny)
    ("Pikachu", 25, None, False),
    ("Pikachu, shiny", 25, None, True),
    ("Seedot, shiny", 273, None, True),
    ("Alolan Sandshrew, shiny (form 52)", 27, 52, True),
    ("A Pokémon the repo can't have yet (#99999)", 99999, None, False),
]


def run(base_arg: str | None, http_factory=HttpClient, out=print) -> int:
    base = base_arg or load_yaml(Path("config/sources.yaml") if Path("config/sources.yaml").exists() else Path("config/sources.example.yaml")).get("uicons", {}).get("default_url")
    if not base:
        out("No UICONS URL given and none in config/sources.yaml")
        return 2
    base = normalise_uicons_base(base)
    settings = Settings.from_env(require_token=False)
    out(f"Repository: {base}\n")
    with tempfile.TemporaryDirectory() as tmp:
        provider = UiconsProvider(http_factory(settings.user_agent, Path(tmp), min_interval_s=0.2, ttl_s=0))
        report = provider.inspect(base)
        out(report.summary() + "\n")
        if not report.usable:
            out("This doesn't look like a UICONS repository (no index.json and no pokemon/25.png).")
            return 1
        out("How some Pokémon would resolve:")
        for label, dex, form, shiny in SAMPLES:
            icon = provider.get(base, PokemonRef(label, "X", dex, form_id=form), shiny)
            if icon is None:
                out(f"  {label:<44} NOTHING (not even 0.png)")
                continue
            note = "exact" if icon.info["uicons_exact"] else ("substitute doll" if icon.info["uicons_substitute"] else "fell back")
            out(f"  {label:<44} {icon.info['uicons_file']:<16} {note}")
        out("\nType icons:")
        index = provider.index(base)
        present = [i for i in range(1, 19) if index is None or index.has("type", f"{i}.png")]
        out(f"  {len(present)}/18 in the repo" + ("" if len(present) == 18 else "; the rest use the bot's bundled icons"))
        return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else None))
