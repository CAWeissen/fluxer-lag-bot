"""End-to-end pipeline test for Phase 6 (streaks + achievements).

Drives the real `LevelsCog.on_message` with fake messages across simulated
days/times, patching the clock and the XP roll for determinism, then asserts
the resulting streak / achievement / XP state in the DB.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_pipeline.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_smoke_pipeline.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402

import app.cogs.levels as levels_mod  # noqa: E402
from app import db, utils  # noqa: E402

GUILD = "1"
UID = "42"
XP_PER_GAIN = 20  # patched roll_xp_gain value


class _FakeUser:
    def __init__(self, uid: str) -> None:
        self.id = uid
        self.bot = False
        self.display_name = "tester"
        self.mention = f"<@{uid}>"
        self.sent: list = []

    async def send(self, embed=None) -> None:
        self.sent.append(embed)


class _FakeMessage:
    _next_id = 1000  # unique snowflake-ish ids for the message log

    def __init__(self, author: _FakeUser, content: str, guild_id: str) -> None:
        self.author = author
        self.content = content
        self.guild_id = guild_id
        self.channel = None
        # Fields the message-log hook (app/cogs/levels.py) reads.
        self.id = _FakeMessage._next_id
        _FakeMessage._next_id += 1
        self.channel_id = "chan1"
        self.created_at = _FakeDatetime._current


class _FakeDatetime:
    """Stand-in for datetime whose now() returns a scripted instant."""

    _current: datetime = datetime(2026, 1, 1, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):  # noqa: N802 - mirrors datetime.now signature
        return cls._current


async def _send(cog, user, when: datetime, count: int = 1) -> None:
    """Send `count` messages, all stamped at `when`."""
    _FakeDatetime._current = when
    for _ in range(count):
        await cog.on_message(_FakeMessage(user, "hello world", GUILD))


async def _run_scenario() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    cog = levels_mod.LevelsCog(bot)
    user = _FakeUser(UID)

    # Determinism: fixed XP roll + patched clock.
    orig_roll = utils.roll_xp_gain
    orig_datetime = levels_mod.datetime
    utils.roll_xp_gain = lambda rng=None: XP_PER_GAIN
    levels_mod.datetime = _FakeDatetime
    try:
        day1 = datetime(2026, 12, 28, 3, 30, tzinfo=timezone.utc)  # Night Owl window

        # Day 1, 03:30: 10 messages -> Night Owl (+100), streak starts at 1.
        await _send(cog, user, day1, count=10)

        row = db.get_xp(UID, GUILD)
        streak = db.get_streak(UID, GUILD)
        earned = db.get_earned_achievements(UID, GUILD)
        assert earned == {"night_owl"}, earned
        assert streak["current_streak"] == 1
        # 20 XP from the first (cooldown-passing) message + 100 flat Night Owl.
        assert row["xp"] == 120, row["xp"]
        assert row["night_owl_messages"] == 10
        assert row["level"] == utils.level_for_xp(120)

        # Days 2-7 at noon: one message each -> streak climbs to 7.
        for offset in range(1, 7):
            await _send(cog, user, day1 + timedelta(days=offset, hours=9))

        row = db.get_xp(UID, GUILD)
        streak = db.get_streak(UID, GUILD)
        earned = db.get_earned_achievements(UID, GUILD)
        assert streak["current_streak"] == 7, streak["current_streak"]
        assert streak["longest_streak"] == 7
        assert "streak_7" in earned
        assert earned == {"night_owl", "streak_7"}, earned
        # 120 + 6*20 (days 2-7) + streak_7 award (base 5 * level 2) = 250.
        assert row["xp"] == 250, row["xp"]
        assert row["messages"] == 16
        assert row["level"] == utils.level_for_xp(250) == 2

        # A same-day extra message is a streak no-op but still counts.
        await _send(cog, user, day1 + timedelta(days=6, hours=10))
        streak = db.get_streak(UID, GUILD)
        row = db.get_xp(UID, GUILD)
        assert streak["current_streak"] == 7  # unchanged (same guild-tz day)
        assert row["messages"] == 17
    finally:
        utils.roll_xp_gain = orig_roll
        levels_mod.datetime = orig_datetime


def test_pipeline_streaks_and_achievements():
    asyncio.run(_run_scenario())


if __name__ == "__main__":
    test_pipeline_streaks_and_achievements()
    print("PASS pipeline: streaks, Night Owl, Streak 7, XP/level all correct")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass