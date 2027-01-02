"""!help consistency: every registered command appears in the help output.

The help text is curated (not introspected) so it stays human-friendly — this
test is the guard against drift: add a command without listing it in
app/cogs/help.py and this suite fails. It also checks the admin-only
subcommands (`!birthday channel`, `!leaderboard channel`, `!events channel`)
are shown only to guild admins.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_help.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_help.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402

from app import db, permissions  # noqa: E402

_COGS = [
    "app.cogs.average",
    "app.cogs.birthday",
    "app.cogs.dice",
    "app.cogs.events",
    "app.cogs.help",
    "app.cogs.lag",
    "app.cogs.levels",
    "app.cogs.mtg",
    "app.cogs.reactions",
    "app.cogs.voice",
    "app.cogs.welcome",
    "app.cogs.wrapped",
]

_ADMIN_ONLY_SUBCOMMANDS = (
    "`!birthday channel ",
    "`!leaderboard channel ",
    "`!events channel ",
)


class _FakeCtx:
    def __init__(self) -> None:
        self.replies: list[str] = []

    async def reply(self, content: str = "", **kwargs) -> None:
        self.replies.append(content)


def _assert_all_listed(bot: fluxer.Bot, text: str) -> None:
    # Every registered command is listed (as `!name` or `!name ...`).
    missing = [
        name for name in bot._commands
        if f"`!{name}`" not in text and f"`!{name} " not in text
    ]
    assert not missing, f"commands missing from !help output: {missing}"


async def _run_check() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    for extension in _COGS:
        await bot.load_extension(extension)

    original = permissions.is_guild_admin

    async def _non_admin(ctx) -> bool:
        return False

    async def _admin(ctx) -> bool:
        return True

    try:
        # -- non-admin: no admin-only subcommands, everything else listed ----
        permissions.is_guild_admin = _non_admin
        ctx = _FakeCtx()
        await bot._commands["help"](ctx)
        assert len(ctx.replies) == 1, ctx.replies
        text = ctx.replies[0]
        _assert_all_listed(bot, text)
        for sub in _ADMIN_ONLY_SUBCOMMANDS:
            assert sub not in text, f"non-admin help leaks {sub}"
        assert "set, view, clear, channel" not in text
        assert "set, view, clear" in text

        # -- admin: admin-only subcommands visible, everything still listed --
        permissions.is_guild_admin = _admin
        ctx = _FakeCtx()
        await bot._commands["help"](ctx)
        assert len(ctx.replies) == 1, ctx.replies
        text = ctx.replies[0]
        _assert_all_listed(bot, text)
        for sub in _ADMIN_ONLY_SUBCOMMANDS:
            assert sub in text, f"admin help is missing {sub}"
    finally:
        permissions.is_guild_admin = original


def test_help_lists_every_command():
    asyncio.run(_run_check())


if __name__ == "__main__":
    test_help_lists_every_command()
    print("PASS help: every registered command is listed; admin subcommands gated")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass