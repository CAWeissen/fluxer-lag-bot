"""Smoke test: every cog loads and the command/listener wiring is present.

This catches import errors and broken setup() across the whole bot without
connecting to the gateway. Run with pytest (`python -m pytest tests/`) or
directly (`python tests/test_smoke.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (config reads
# env at import time; load_dotenv does not override existing env vars).
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_smoke.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402

from app import db  # noqa: E402

_COGS = [
    "app.cogs.average",
    "app.cogs.birthday",
    "app.cogs.dice",
    "app.cogs.help",
    "app.cogs.lag",
    "app.cogs.levels",
    "app.cogs.mtg",
    "app.cogs.voice",
    "app.cogs.welcome",
]

_COMMANDS = [
    "lag",        # lag.py
    "average",    # average.py
    "birthday",   # birthday.py
    "help",       # help.py
    "rank",       # levels.py
    "achievements",  # levels.py (Phase 6)
    "leaderboard",   # levels.py
    "d4", "d6", "d8", "d10", "d12", "d20", "d100",  # dice.py
    "statroll",  # dice.py
    "mtg",       # mtg.py (Scryfall: card/art/price/rulings)
]


async def _check() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    for extension in _COGS:
        await bot.load_extension(extension)

    # All cogs loaded.
    assert len(bot._cogs) == len(_COGS), f"cogs loaded: {list(bot._cogs)}"

    # Every expected command is registered.
    missing = [c for c in _COMMANDS if c not in bot._commands]
    assert not missing, f"missing commands: {missing}"


def test_cogs_load_and_commands_registered():
    asyncio.run(_check())


if __name__ == "__main__":
    test_cogs_load_and_commands_registered()
    print("PASS smoke: 9 cogs loaded, all commands registered")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass