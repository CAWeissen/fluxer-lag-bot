"""Monthly leaderboard scheduling: the due-date gate and the post flow.

The loop's time gate is a pure helper (utils.monthly_leaderboard_due), tested
directly; the post flow is exercised through scheduler._post_monthly_leaderboard
with a fake bot and an injectable clock.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_scheduler.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_scheduler.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, scheduler, utils  # noqa: E402

TZ = ZoneInfo("UTC")  # config.GUILD_TIMEZONE defaults to UTC
POST_HOUR = 12
NOON_ON_THE_1ST = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Pure due-date gate
# ---------------------------------------------------------------------------


def test_monthly_leaderboard_due():
    # 1st of the month at/after noon -> due.
    assert utils.monthly_leaderboard_due(NOON_ON_THE_1ST, None, POST_HOUR) is True
    assert utils.monthly_leaderboard_due(
        datetime(2026, 12, 1, 13, 30, tzinfo=TZ), "2026-11", POST_HOUR
    ) is True  # new month, marker is stale

    # Already posted this month -> not due.
    assert utils.monthly_leaderboard_due(NOON_ON_THE_1ST, "2026-12", POST_HOUR) is False

    # Wrong day -> not due.
    assert utils.monthly_leaderboard_due(
        datetime(2026, 12, 2, 12, 0, tzinfo=TZ), None, POST_HOUR
    ) is False

    # Too early on the 1st -> not due.
    assert utils.monthly_leaderboard_due(
        datetime(2026, 12, 1, 11, 59, tzinfo=TZ), None, POST_HOUR
    ) is False


# ---------------------------------------------------------------------------
# Post flow (fake bot)
# ---------------------------------------------------------------------------


class _FakeUser:
    def __init__(self, display_name: str) -> None:
        self.display_name = display_name


class _FakeChannel:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, content: str = "", **kwargs) -> None:
        self.sent.append(content)


class _FakeGuild:
    def __init__(self, guild_id: str) -> None:
        self.id = guild_id
        self.name = "LAG"


class _FakeBot:
    def __init__(self, guild_id: str) -> None:
        self.guilds = [_FakeGuild(guild_id)]
        self.channel = _FakeChannel()
        self.names: dict[str, str] = {}

    async def fetch_user(self, user_id: str) -> _FakeUser:
        return _FakeUser(self.names.get(user_id, f"user {user_id}"))

    async def fetch_channel(self, channel_id: str) -> _FakeChannel:
        return self.channel


async def _post_flow() -> None:
    db.init_db()
    guild = "500"
    bot = _FakeBot(guild)
    bot.names = {"1": "Ada", "2": "Bob"}

    # Not configured / wrong day / too early -> nothing happens.
    await scheduler._post_monthly_leaderboard(bot, now_utc=NOON_ON_THE_1ST)
    assert bot.channel.sent == []

    db.set_guild_setting(guild, "leaderboard_channel_id", "555")

    # Empty leaderboard -> no post, no marker (a later pass can still post).
    await scheduler._post_monthly_leaderboard(bot, now_utc=NOON_ON_THE_1ST)
    assert bot.channel.sent == []
    assert db.get_guild_settings(guild)["last_leaderboard_post"] is None

    # Seed XP and post.
    db.record_xp_message("1", guild, xp=420, level=2, messages=40, last_xp_gain_at=None)
    db.record_xp_message("2", guild, xp=50, level=0, messages=5, last_xp_gain_at=None)
    await scheduler._post_monthly_leaderboard(bot, now_utc=NOON_ON_THE_1ST)

    assert len(bot.channel.sent) == 1
    msg = bot.channel.sent[0]
    assert "🏆 LAG Leaderboard — December 2026" in msg
    assert "🥇 **Ada** — Level 2 (420 XP)" in msg
    assert "🥈 **Bob** — Level 0 (50 XP)" in msg
    assert db.get_guild_settings(guild)["last_leaderboard_post"] == "2026-12"

    # Same month again -> no double post.
    await scheduler._post_monthly_leaderboard(
        bot, now_utc=datetime(2026, 12, 1, 13, 0, tzinfo=timezone.utc)
    )
    assert len(bot.channel.sent) == 1

    # Next month -> posts again and moves the marker.
    await scheduler._post_monthly_leaderboard(
        bot, now_utc=datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    )
    assert len(bot.channel.sent) == 2
    assert "January 2027" in bot.channel.sent[1]
    assert db.get_guild_settings(guild)["last_leaderboard_post"] == "2027-01"


async def _failed_post_is_retried() -> None:
    db.init_db()
    guild = "501"
    db.record_xp_message("1", guild, xp=10, level=0, messages=1, last_xp_gain_at=None)
    db.set_guild_setting(guild, "leaderboard_channel_id", "555")

    class _BrokenBot(_FakeBot):
        async def fetch_channel(self, channel_id: str) -> _FakeChannel:
            raise RuntimeError("channel gone")

    bot = _BrokenBot(guild)
    await scheduler._post_monthly_leaderboard(bot, now_utc=NOON_ON_THE_1ST)
    # A failed post must not mark the month — the next pass retries.
    assert db.get_guild_settings(guild)["last_leaderboard_post"] is None


def test_monthly_post_flow():
    asyncio.run(_post_flow())


def test_monthly_failed_post_is_retried():
    asyncio.run(_failed_post_is_retried())


if __name__ == "__main__":
    test_monthly_leaderboard_due()
    print("PASS scheduler: monthly leaderboard due-date gate")
    test_monthly_post_flow()
    print("PASS scheduler: monthly leaderboard posts once per month")
    test_monthly_failed_post_is_retried()
    print("PASS scheduler: failed monthly post is retried")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass