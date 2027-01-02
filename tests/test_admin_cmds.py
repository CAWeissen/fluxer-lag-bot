"""Admin-only subcommand gating: `!leaderboard channel`, `!birthday channel`,
`!events channel`.

Checks that the MANAGE_GUILD guard actually gates (admin sets the channel,
non-admin is refused and nothing is written) and that the usage text hides
the admin subcommand from non-admins. Each scenario uses its own guild id —
the throwaway DB persists across tests in one run.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_admin_cmds.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_admin.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402
from fluxer.enums import Permissions  # noqa: E402

from app import db  # noqa: E402

ADMIN_ID = 111
PLAIN_ID = 222
# Channel mentions need 15+ digit snowflakes (see _CHANNEL_MENTION_RE).
CH_LB = "555555555555555555"
CH_BD = "777777777777777777"
CH_EV = "888888888888888888"


class _FakeHttp:
    """Stand-in for ctx._http, enough for fluxer.checks.has_permission."""

    def __init__(self, member_roles: list[str], role_perms: dict[str, int]) -> None:
        self._member_roles = member_roles
        self._role_perms = role_perms

    async def get_guild(self, guild_id: str) -> dict:
        return {"owner_id": "999999"}  # nobody in these tests is the owner

    async def get_guild_member(self, guild_id: str, user_id: int) -> dict:
        return {"roles": self._member_roles}

    async def get_guild_roles(self, guild_id: str) -> list[dict]:
        # @everyone (id == guild_id) always contributes, then the named roles.
        roles = [{"id": guild_id, "permissions": "0"}]
        roles += [
            {"id": rid, "permissions": str(perms)}
            for rid, perms in self._role_perms.items()
        ]
        return roles


class _FakeChannel:
    def __init__(self, channel_id: str, guild_id: str) -> None:
        self.id = channel_id
        self.guild_id = guild_id
        self.mention = f"<#{channel_id}>"


class _FakeCtx:
    def __init__(self, http: _FakeHttp, author_id: int, guild_id: str) -> None:
        self.guild_id = guild_id
        self.author = SimpleNamespace(id=author_id)
        self._http = http
        self.replies: list[str] = []

    async def reply(self, content: str = "", **kwargs) -> None:
        self.replies.append(content)


def _admin_http() -> _FakeHttp:
    return _FakeHttp(["10"], {"10": int(Permissions.MANAGE_GUILD)})


def _plain_http() -> _FakeHttp:
    return _FakeHttp([], {})


async def _make_bot(channels: dict[str, _FakeChannel]) -> fluxer.Bot:
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.birthday")
    await bot.load_extension("app.cogs.events")
    await bot.load_extension("app.cogs.levels")

    async def _fetch_channel(channel_id: str) -> _FakeChannel:
        return channels[channel_id]

    bot.fetch_channel = _fetch_channel
    return bot


async def _admin_can_set_channels() -> None:
    db.init_db()
    guild = "700"
    channels = {
        CH_LB: _FakeChannel(CH_LB, guild),
        CH_BD: _FakeChannel(CH_BD, guild),
        CH_EV: _FakeChannel(CH_EV, guild),
    }
    bot = await _make_bot(channels)

    ctx = _FakeCtx(_admin_http(), ADMIN_ID, guild)
    await bot._invoke_command(bot._commands["leaderboard"], ctx, f"channel <#{CH_LB}>")
    assert db.get_guild_settings(guild)["leaderboard_channel_id"] == CH_LB
    assert "noon on the 1st" in ctx.replies[-1]

    ctx = _FakeCtx(_admin_http(), ADMIN_ID, guild)
    await bot._invoke_command(bot._commands["birthday"], ctx, f"channel <#{CH_BD}>")
    assert db.get_guild_settings(guild)["birthday_channel_id"] == CH_BD
    assert "📣" in ctx.replies[-1]

    ctx = _FakeCtx(_admin_http(), ADMIN_ID, guild)
    await bot._invoke_command(bot._commands["events"], ctx, f"channel <#{CH_EV}>")
    assert db.get_guild_settings(guild)["announcements_channel_id"] == CH_EV
    assert "📅" in ctx.replies[-1]


async def _non_admin_is_refused() -> None:
    db.init_db()
    guild = "701"  # fresh guild: no settings row exists yet
    bot = await _make_bot({"555": _FakeChannel("555", guild)})

    ctx = _FakeCtx(_plain_http(), PLAIN_ID, guild)
    await bot._invoke_command(bot._commands["leaderboard"], ctx, "channel #555")
    assert "permission" in ctx.replies[-1].lower()
    assert db.get_guild_settings(guild) is None  # nothing written

    ctx = _FakeCtx(_plain_http(), PLAIN_ID, guild)
    await bot._invoke_command(bot._commands["birthday"], ctx, "channel #555")
    assert "permission" in ctx.replies[-1].lower()
    assert db.get_guild_settings(guild) is None

    ctx = _FakeCtx(_plain_http(), PLAIN_ID, guild)
    await bot._invoke_command(bot._commands["events"], ctx, "channel #555")
    assert "permission" in ctx.replies[-1].lower()
    assert db.get_guild_settings(guild) is None


async def _usage_text_is_gated() -> None:
    db.init_db()
    bot = await _make_bot({})

    # Plain `!birthday` shows usage without the admin subcommand...
    ctx = _FakeCtx(_plain_http(), PLAIN_ID, "702")
    await bot._invoke_command(bot._commands["birthday"], ctx, "")
    assert "`!birthday clear`" in ctx.replies[-1]
    assert "channel" not in ctx.replies[-1]

    # ...admins see the channel line.
    ctx = _FakeCtx(_admin_http(), ADMIN_ID, "702")
    await bot._invoke_command(bot._commands["birthday"], ctx, "")
    assert "`!birthday channel" in ctx.replies[-1]

    # `!events` usage hides the channel subcommand from non-admins...
    ctx = _FakeCtx(_plain_http(), PLAIN_ID, "703")
    await bot._invoke_command(bot._commands["events"], ctx, "")
    assert "`!events channel" not in ctx.replies[-1]

    # ...admins see it.
    ctx = _FakeCtx(_admin_http(), ADMIN_ID, "703")
    await bot._invoke_command(bot._commands["events"], ctx, "")
    assert "`!events channel" in ctx.replies[-1]


def test_admin_can_set_channels():
    asyncio.run(_admin_can_set_channels())


def test_non_admin_is_refused():
    asyncio.run(_non_admin_is_refused())


def test_usage_text_is_gated():
    asyncio.run(_usage_text_is_gated())


if __name__ == "__main__":
    test_admin_can_set_channels()
    print("PASS admin cmds: admins can set the leaderboard/birthday/events channels")
    test_non_admin_is_refused()
    print("PASS admin cmds: non-admins are refused, nothing written")
    test_usage_text_is_gated()
    print("PASS admin cmds: usage text hides admin subcommands from non-admins")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass