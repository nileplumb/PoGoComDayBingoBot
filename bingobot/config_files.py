"""Your config files are yours: they are created from the shipped ``*.example.yaml`` on first run and never overwritten.

``config/*.example.yaml`` are the defaults and are tracked in git; ``config/*.yaml`` are the live copies you edit and are git-ignored, so
pulling an update never clobbers them. When an update adds an option to an example that your copy lacks, the bot says so at start-up
(the built-in default is used until you copy the block across).
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import yaml

log = logging.getLogger(__name__)
SUFFIX = ".example.yaml"
PACKAGED_EXAMPLES = Path(__file__).resolve().parent.parent / "config"


def _top_level_keys(path: Path) -> set[str]:
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return set()
    return set(data) if isinstance(data, dict) else set()


def ensure_user_configs(config_dir: Path, examples_dir: Path | None = None) -> list[str]:
    """Create any missing ``<name>.yaml`` from ``<name>.example.yaml`` (looked for in ``config_dir``, then the project's own config
    folder, so a custom BINGO_CONFIG_DIR works too). Returns the names created. Existing files are never touched."""
    config_dir.mkdir(parents=True, exist_ok=True)
    examples: dict[str, Path] = {}
    for folder in (examples_dir or PACKAGED_EXAMPLES, config_dir):  # config_dir last: its own examples win
        for path in sorted(folder.glob(f"*{SUFFIX}")):
            examples[path.name[: -len(SUFFIX)]] = path
    created = []
    for name, example in sorted(examples.items()):
        live = config_dir / f"{name}.yaml"
        if not live.exists():
            shutil.copyfile(example, live)
            created.append(live.name)
            log.info("created your config file from the example (edit it freely)", extra={"file": str(live), "example": example.name})
            continue
        missing = sorted(_top_level_keys(example) - _top_level_keys(live))
        if missing:
            log.warning("your config file lacks options added in the example; defaults apply until you copy them across",
                        extra={"file": live.name, "example": example.name, "options": ", ".join(missing)})
    return created
