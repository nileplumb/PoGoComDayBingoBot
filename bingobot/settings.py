from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # optional convenience; the bot also works with real environment variables
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    discord_token: str
    data_dir: Path
    config_dir: Path
    user_agent: str
    seed_salt: str
    default_uicons_url: str | None
    log_level: str
    log_json: bool
    log_file: str | None
    log_max_mb: float
    log_backups: int
    default_type_uicons_url: str | None = None  # type icons' own source (BINGO_TYPE_UICONS_URL); empty = bundled

    @classmethod
    def from_env(cls, require_token: bool = True) -> Settings:
        token = os.environ.get("DISCORD_TOKEN", "")
        if require_token and not token:
            raise SystemExit("DISCORD_TOKEN is not set (see .env.example)")
        contact = os.environ.get("BINGO_CONTACT", "unset")
        return cls(
            discord_token=token,
            data_dir=Path(os.environ.get("BINGO_DATA_DIR", "data")),
            config_dir=Path(os.environ.get("BINGO_CONFIG_DIR", "config")),
            user_agent=os.environ.get("BINGO_USER_AGENT", f"CommunityDayBingoBot/0.1 (contact: {contact})"),
            seed_salt=os.environ.get("BINGO_SEED_SALT", "bingo"),
            default_uicons_url=os.environ.get("BINGO_UICONS_URL") or None,
            default_type_uicons_url=os.environ.get("BINGO_TYPE_UICONS_URL") or None,
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
            log_json=os.environ.get("LOG_JSON", "0") == "1",
            log_file=os.environ.get("LOG_FILE", "logs/bingo.log") or None,  # LOG_FILE= (empty) turns file logging off
            log_max_mb=float(os.environ.get("LOG_MAX_MB", "5")),
            log_backups=int(os.environ.get("LOG_BACKUPS", "5")),
        )
