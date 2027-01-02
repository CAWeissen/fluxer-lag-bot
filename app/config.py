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

def _normalize_api_url(raw: str) -> str | None:
    """Normalize the FLUXER_API_URL setting.

    Returns None when unset/empty, which makes fluxer.py fall back to its
    default hosted instance (https://api.fluxer.app/v1). Otherwise ensures a
    scheme is present and strips any trailing slash.
    """
    value = raw.strip().rstrip("/")
    if not value:
        return None
    if not value.startswith(("http://", "https://")):
        value = f"https://{value}"
    return value


def _normalize_gateway_url(raw: str) -> str | None:
    """Normalize the GATEWAY_URL setting.

    Returns None when unset/empty, which makes fluxer.py discover the gateway
    URL from the instance via GET /gateway/bot. Otherwise ensures a ws/wss
    scheme is present and strips any trailing slash.
    """
    value = raw.strip().rstrip("/")
    if not value:
        return None
    if not value.startswith(("ws://", "wss://", "http://", "https://")):
        value = f"wss://{value}"
    return value


def _parse_bool(raw: str, default: bool) -> bool:
    """Parse a 0/1/true/false/yes/no/on/off env value, falling back to default."""
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return default


def _parse_int(raw: str, default: int) -> int:
    """Parse an int env value, falling back to default when unset/invalid."""
    try:
        return int(raw.strip())
    except ValueError:
        return default


BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
PREFIX: str = os.getenv("PREFIX", "!")
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "data/lag.db")
GUILD_TIMEZONE: str = os.getenv("GUILD_TIMEZONE", "UTC")

# Base URL of the Fluxer instance API the bot should use, including the
# version path (e.g. https://chat.lags.gg/api/v1). Leave empty for the
# hosted instance. The gateway URL is discovered from this base by default.
FLUXER_API_URL: str | None = _normalize_api_url(os.getenv("FLUXER_API_URL", ""))

# Gateway WebSocket URL (e.g. wss://chat.lags.gg/gateway). Leave empty to
# discover it from the instance via GET /gateway/bot. Set this manually only
# if discovery returns an address the bot cannot reach.
GATEWAY_URL: str | None = _normalize_gateway_url(os.getenv("GATEWAY_URL", ""))

# Presence (0/1). Note: fluxer.py never sends presence automatically (its
# IDENTIFY payload carries no presence field), so presence is always
# effectively off; the flag is accepted for parity with other Fluxer bots.
GATEWAY_PRESENCE_ENABLED: bool = _parse_bool(
    os.getenv("GATEWAY_PRESENCE_ENABLED", ""), default=False
)

# Local hour (0-23, guild timezone) from which birthday announcements are
# posted. The scheduler checks every 15 minutes and announces on the first
# pass at or after this hour. Clamped to a valid hour.
BIRTHDAY_ANNOUNCE_HOUR: int = min(23, max(0, _parse_int(os.getenv("BIRTHDAY_ANNOUNCE_HOUR", "9"), 9)))

# Minimum seconds between XP gains per user (anti-spam cooldown for leveling).
# Messages during the cooldown still count toward the message total.
XP_COOLDOWN_SECONDS: int = max(0, _parse_int(os.getenv("XP_COOLDOWN_SECONDS", "60"), 60))

# XP awarded per full minute of voice time, granted when a voice session ends
# (disconnect or move). Stream sub-sessions don't award XP on their own —
# streaming time is a subset of voice time. 0 disables voice XP entirely.
VOICE_XP_PER_MINUTE: int = max(0, _parse_int(os.getenv("VOICE_XP_PER_MINUTE", "1"), 1))

# Voice channel that counts as AFK: time spent there earns neither XP nor
# voice/stream achievement progress (sessions are not recorded at all).
# Leave empty to disable AFK exclusion.
AFK_CHANNEL_ID: str | None = os.getenv("AFK_CHANNEL_ID", "").strip() or None

# When the LAG server was founded (YYYY-MM-DD, guild timezone). Used for the
# annual server-anniversary post. Leave empty to disable the anniversary.
SERVER_FOUNDED_AT: str = os.getenv("SERVER_FOUNDED_AT", "").strip()

# Master switch for scheduled event posts (server anniversary + year in
# review). Monthly snapshots/leaderboard and birthdays are unaffected.
EVENT_MESSAGES: bool = _parse_bool(os.getenv("EVENT_MESSAGES", "1"), default=True)

# Welcome DM sent when a member joins, with {member} and {server} placeholders.
# A template that fails to render falls back to the default at runtime.
DEFAULT_WELCOME_TEMPLATE = "Welcome to **{server}**, {member}! 🎉 Glad to have you here."
WELCOME_TEMPLATE: str = os.getenv("WELCOME_TEMPLATE", "").strip() or DEFAULT_WELCOME_TEMPLATE

_level_name = os.getenv("LOG_LEVEL", "INFO").strip().upper()
LOG_LEVEL: int = getattr(logging, _level_name, logging.INFO)


def require_token() -> str:
    """Return the bot token, or exit with a helpful message if it is missing."""
    if not BOT_TOKEN:
        raise SystemExit(
            "BOT_TOKEN is not set. Copy .env.example to .env and paste your bot token."
        )
    return BOT_TOKEN