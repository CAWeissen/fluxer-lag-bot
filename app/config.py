"""Environment + runtime configuration.

Settings come from environment variables (and a local `.env` file via
python-dotenv). Secrets like the bot token live in `.env`, never in code.
"""
from __future__ import annotations

import logging
import os

from dotenv import load_dotenv

# Load .env from the working directory if present (no-op otherwise).
load_dotenv()

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
PREFIX: str = os.getenv("PREFIX", "!")
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "data/lag.db")
GUILD_TIMEZONE: str = os.getenv("GUILD_TIMEZONE", "UTC")

_level_name = os.getenv("LOG_LEVEL", "INFO").strip().upper()
LOG_LEVEL: int = getattr(logging, _level_name, logging.INFO)


def require_token() -> str:
    """Return the bot token, or exit with a helpful message if it is missing."""
    if not BOT_TOKEN:
        raise SystemExit(
            "BOT_TOKEN is not set. Copy .env.example to .env and paste your bot token."
        )
    return BOT_TOKEN