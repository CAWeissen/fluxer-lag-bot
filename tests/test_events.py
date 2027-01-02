"""Scheduled events: monthly snapshots, year in review, server anniversary,
and reaction counting.

Pure helpers (xp_deltas, format_duration_hm, year_window_utc) are tested
directly; the post flows run through the scheduler functions with a fake bot
and an injectable clock, mirroring tests/test_scheduler.py.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_events.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_events.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402
from fluxer.models.reaction import PartialEmoji  # noqa: E402

from app import db, scheduler, utils  # noqa: E402

TZ = timezone.utc  # config.GUILD_TIMEZONE defaults to UTC
UTC = timezone.utc
CH = "999888777666555444"  # announcements channel (15+ digit snowflake)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_pure_helpers():
    # xp_deltas: end minus baseline; users missing from baseline count fully.
    baseline = [{"user_id": "1", "xp": 100, "messages": 10, "level": 1}]
    end = [
        {"user_id": "1", "xp": 600, "messages": 60, "level": 3},
        {"user_id": "2", "xp": 50, "messages": 5, "level": 2},
    ]
    d = utils.xp_deltas(baseline, end)
    assert d["1"] == {"xp": 500, "messages": 50, "level": 2}
    assert d["2"] == {"xp": 50, "messages": 5, "level": 2}  # no baseline -> full total

    # format_duration_hm.
    assert utils.format_duration_hm(7200) == "2h"
    assert utils.format_duration_hm(3600) == "1h"
    assert utils.format_duration_hm(5400) == "1h 30m"
    assert utils.format_duration_hm(1800) == "30m"
    assert utils.format_duration_hm(-5) == "0m"

    # year_window_utc returns [Jan 1, Jan 1 next year) in UTC ISO form.
    start, end_iso = utils.year_window_utc(2026, utils.resolve_tz("UTC"))
    assert start.startswith("2026-01-01")
    assert end_iso.startswith("2027-01-01")

    # longest_day_streak: plain consecutive days, no grace.
    assert utils.longest_day_streak([]) == 0
    assert utils.longest_day_streak([date(2026, 5, 1)]) == 1
    assert utils.longest_day_streak(
        [date(2026, 5, 1), date(2026, 5, 2), date(2026, 5, 3)]
    ) == 3
    # A gap breaks the run; duplicates don't extend it.
    assert utils.longest_day_streak(
        [date(2026, 5, 1), date(2026, 5, 2), date(2026, 5, 4), date(2026, 5, 5)]
    ) == 2
    assert utils.longest_day_streak(
        [date(2026, 5, 1), date(2026, 5, 1), date(2026, 5, 2)]
    ) == 2


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeUser:
    def __init__(self, display_name: str) -> None:
        self.display_name = display_name
        self.bot = False


class _FakeChannel:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, content: str = "", **kwargs) -> None:
        self.sent.append(content)


class _FakeGuild:
    def __init__(self, guild_id: str, member_count: int | None = None) -> None:
        self.id = guild_id
        self.name = "LAG"
        self.member_count = member_count


class _FakeBot:
    def __init__(self, guild_id: str, member_count: int | None = None) -> None:
        self.guilds = [_FakeGuild(guild_id, member_count)]
        self.channel = _FakeChannel()
        self.names: dict[str, str] = {}

    async def fetch_user(self, user_id: str) -> _FakeUser:
        return _FakeUser(self.names.get(user_id, f"user {user_id}"))

    async def fetch_channel(self, channel_id: str) -> _FakeChannel:
        return self.channel


def _seed_voice(guild: str, user: str, start: str, end: str) -> None:
    sid = db.open_voice_session(guild, user, "chan1", "voice", start)
    db.close_voice_session(sid, end)


# ---------------------------------------------------------------------------
# Monthly snapshot loop
# ---------------------------------------------------------------------------


async def _snapshot_flow() -> None:
    db.init_db()
    guild = "800"
    bot = _FakeBot(guild)
    db.record_xp_message("1", guild, xp=100, level=1, messages=10, last_xp_gain_at=None)

    # First pass of the month snapshots.
    jan = datetime(2027, 1, 1, 0, 5, tzinfo=UTC)
    await scheduler._take_monthly_snapshot(bot, now_utc=jan)
    assert db.get_latest_snapshot_month(guild) == "2027-01"
    rows = db.get_monthly_stats(guild, "2027-01")
    assert len(rows) == 1
    assert rows[0]["xp"] == 100

    # Same month again -> no re-snapshot (marker unchanged, values not refetched
    # needlessly). Bump xp and confirm the snapshot is NOT refreshed mid-month.
    db.record_xp_message("1", guild, xp=999, level=5, messages=99, last_xp_gain_at=None)
    await scheduler._take_monthly_snapshot(bot, now_utc=datetime(2027, 1, 15, 9, 0, tzinfo=UTC))
    assert db.get_monthly_stats(guild, "2027-01")[0]["xp"] == 100

    # Next month -> snapshots again, picking up the new totals.
    await scheduler._take_monthly_snapshot(bot, now_utc=datetime(2027, 2, 1, 0, 5, tzinfo=UTC))
    assert db.get_latest_snapshot_month(guild) == "2027-02"
    assert db.get_monthly_stats(guild, "2027-02")[0]["xp"] == 999


# ---------------------------------------------------------------------------
# Year in review
# ---------------------------------------------------------------------------


def _seed_year(guild: str) -> None:
    # Baseline (start of 2026): user 1 = 100xp/10msg, user 2 = 50xp/5msg.
    db.record_xp_message("1", guild, xp=100, level=1, messages=10, last_xp_gain_at=None)
    db.record_xp_message("2", guild, xp=50, level=0, messages=5, last_xp_gain_at=None)
    db.snapshot_monthly_stats(guild, "2026-01")
    # End of 2026 totals (the review re-snapshots 2027-01 from these).
    db.record_xp_message("1", guild, xp=600, level=3, messages=60, last_xp_gain_at=None)
    db.record_xp_message("2", guild, xp=200, level=1, messages=25, last_xp_gain_at=None)
    # Voice: user 1 a 2h call, user 2 a 1h call (both in 2026).
    _seed_voice(guild, "1", "2026-06-01T10:00:00+00:00", "2026-06-01T12:00:00+00:00")
    _seed_voice(guild, "2", "2026-07-01T10:00:00+00:00", "2026-07-01T11:00:00+00:00")
    # New members + achievements in 2026.
    db.record_member_join(guild, "3", "2026-03-15T00:00:00+00:00")
    db.record_member_join(guild, "4", "2026-08-20T00:00:00+00:00")
    db.record_achievement("1", guild, "msg_100", "2026-05-01T00:00:00+00:00")
    db.record_achievement("2", guild, "msg_100", "2026-06-01T00:00:00+00:00")
    # Reactions in 2026: 😂 x3, 🎉 x2 (all given by user 1).
    for _ in range(3):
        db.record_reaction_given(guild, "1", 2026, "😂", "😂")
    for _ in range(2):
        db.record_reaction_given(guild, "1", 2026, "🎉", "🎉")


async def _year_review_flow() -> None:
    db.init_db()
    guild = "801"
    _seed_year(guild)
    bot = _FakeBot(guild)
    bot.names = {"1": "Ada", "2": "Bob"}
    local = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)

    await scheduler._post_year_in_review(bot, _FakeGuild(guild), CH, local)

    assert len(bot.channel.sent) == 1
    msg = bot.channel.sent[0]
    assert "📊 **LAG — 2026 Year in Review**" in msg
    assert "🎤 **3 hours** in voice together" in msg
    assert "longest call **2h** (Ada)" in msg
    assert "💬 **70 messages** · **650 XP** earned" in msg
    assert "🌱 **2 new members** joined" in msg
    assert "🏅 **2 achievements** unlocked" in msg
    assert "😜 **5 reactions** given — top: 😂 ×3, 🎉 ×2" in msg
    assert "🎤 Voice: 🥇 Ada **2h** · 🥈 Bob **1h**" in msg
    assert "💬 Chat: 🥇 Ada **500 XP** · 🥈 Bob **150 XP**" in msg

    # Marked for the posting year; a second pass does not double-post.
    assert db.event_announcement_done(guild, "year_review", 2027)
    await scheduler._post_year_in_review(bot, _FakeGuild(guild), CH, local)
    assert len(bot.channel.sent) == 1


async def _year_review_no_baseline_skips() -> None:
    db.init_db()
    guild = "802"  # no baseline snapshot for 2026-01
    bot = _FakeBot(guild)
    local = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)

    await scheduler._post_year_in_review(bot, _FakeGuild(guild), CH, local)

    assert bot.channel.sent == []  # nothing posted
    assert db.event_announcement_done(guild, "year_review", 2027)  # skipped permanently


async def _year_review_failed_post_retried() -> None:
    db.init_db()
    guild = "803"
    _seed_year(guild)

    class _BrokenBot(_FakeBot):
        async def fetch_channel(self, channel_id: str) -> _FakeChannel:
            raise RuntimeError("channel gone")

    bot = _BrokenBot(guild)
    local = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    await scheduler._post_year_in_review(bot, _FakeGuild(guild), CH, local)
    assert not db.event_announcement_done(guild, "year_review", 2027)  # retry next pass


# ---------------------------------------------------------------------------
# Server anniversary
# ---------------------------------------------------------------------------


async def _anniversary_flow() -> None:
    db.init_db()
    guild = "804"
    db.record_xp_message("1", guild, xp=10, level=0, messages=100, last_xp_gain_at=None)
    _seed_voice(guild, "1", "2021-01-01T00:00:00+00:00", "2021-01-01T05:00:00+00:00")
    bot = _FakeBot(guild, member_count=42)
    local = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    founded = date(2020, 6, 15)

    await scheduler._post_server_anniversary(bot, _FakeGuild(guild, 42), CH, founded, local)

    assert len(bot.channel.sent) == 1
    msg = bot.channel.sent[0]
    assert "🎉 **LAG** is **6 years** old today!" in msg
    assert "👥 **42 members**" in msg
    assert "💬 **100 messages**" in msg
    assert "🎤 **5 hours** in voice since founding" in msg

    assert db.event_announcement_done(guild, "anniversary", 2026)
    await scheduler._post_server_anniversary(bot, _FakeGuild(guild, 42), CH, founded, local)
    assert len(bot.channel.sent) == 1  # no double-post


async def _anniversary_under_a_year_is_skipped() -> None:
    db.init_db()
    guild = "805"
    bot = _FakeBot(guild)
    # Founded the same year as the check -> fewer than 1 full year -> nothing.
    await scheduler._post_server_anniversary(
        bot, _FakeGuild(guild), CH, date(2026, 6, 15), datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    )
    assert bot.channel.sent == []
    assert not db.event_announcement_done(guild, "anniversary", 2026)


# ---------------------------------------------------------------------------
# _check_events dispatch (time + channel gating)
# ---------------------------------------------------------------------------


async def _check_events_gating() -> None:
    db.init_db()
    guild = "806"
    _seed_year(guild)
    bot = _FakeBot(guild)
    bot.names = {"1": "Ada", "2": "Bob"}
    db.set_guild_setting(guild, "announcements_channel_id", CH)

    # No channel configured -> nothing (use a guild without the setting).
    guild2 = "807"
    _seed_year(guild2)
    bot2 = _FakeBot(guild2)
    await scheduler._check_events(bot2, now_utc=datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    assert bot2.channel.sent == []

    # Before noon on Jan 1 -> not due yet.
    await scheduler._check_events(bot, now_utc=datetime(2027, 1, 1, 11, 0, tzinfo=UTC))
    assert bot.channel.sent == []

    # At noon on Jan 1 -> year in review posts.
    await scheduler._check_events(bot, now_utc=datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    assert len(bot.channel.sent) == 1
    assert "Year in Review" in bot.channel.sent[0]


# ---------------------------------------------------------------------------
# Reaction cog
# ---------------------------------------------------------------------------


async def _reaction_cog() -> None:
    db.init_db()
    guild = "808"
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.reactions")
    cog = bot._cogs["ReactionsCog"]

    class _Human:
        bot = False

    async def _fetch_user(user_id: str) -> _Human:
        return _Human()

    bot.fetch_user = _fetch_user
    year = datetime.now(TZ).year

    # A human's unicode reaction is counted (per-user and per-message).
    ev = SimpleNamespace(
        guild_id=guild, user_id=1, message_id=1001, emoji=PartialEmoji(name="😂")
    )
    await cog.on_raw_reaction_add(ev)
    rows = db.get_guild_year_reactions(guild, year)
    assert sum(r["count"] for r in rows) == 1
    assert db.get_user_year_reactions(guild, "1", year)[0]["count"] == 1

    # A custom reaction is counted under its custom key.
    ev = SimpleNamespace(
        guild_id=guild,
        user_id=2,
        message_id=1002,
        emoji=PartialEmoji(name="party", id=123456),
    )
    await cog.on_raw_reaction_add(ev)
    rows = db.get_guild_year_reactions(guild, year)
    assert sum(r["count"] for r in rows) == 2
    assert any(r["emoji_key"] == "custom:123456" for r in rows)
    assert db.get_user_year_reactions(guild, "2", year)[0]["emoji_key"] == "custom:123456"

    # DM reactions (guild_id None) are ignored.
    ev = SimpleNamespace(
        guild_id=None, user_id=3, message_id=1003, emoji=PartialEmoji(name="😂")
    )
    await cog.on_raw_reaction_add(ev)
    assert sum(r["count"] for r in db.get_guild_year_reactions(guild, year)) == 2

    # Bot reactions are ignored.
    class _BotUser:
        bot = True

    async def _fetch_bot(user_id: str) -> _BotUser:
        return _BotUser()

    bot.fetch_user = _fetch_bot
    cog._bot_cache.clear()
    ev = SimpleNamespace(
        guild_id=guild, user_id=9, message_id=1004, emoji=PartialEmoji(name="😂")
    )
    await cog.on_raw_reaction_add(ev)
    assert sum(r["count"] for r in db.get_guild_year_reactions(guild, year)) == 2


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


def test_pure_helpers_runner():
    test_pure_helpers()


def test_snapshot():
    asyncio.run(_snapshot_flow())


def test_year_review():
    asyncio.run(_year_review_flow())


def test_year_review_no_baseline():
    asyncio.run(_year_review_no_baseline_skips())


def test_year_review_retry():
    asyncio.run(_year_review_failed_post_retried())


def test_anniversary():
    asyncio.run(_anniversary_flow())


def test_anniversary_under_a_year():
    asyncio.run(_anniversary_under_a_year_is_skipped())


def test_check_events_gating():
    asyncio.run(_check_events_gating())


def test_reaction_cog():
    asyncio.run(_reaction_cog())


if __name__ == "__main__":
    test_pure_helpers_runner()
    print("PASS events: pure helpers (xp_deltas, format_duration_hm, year_window_utc)")
    test_snapshot()
    print("PASS events: monthly snapshot runs once per month")
    test_year_review()
    print("PASS events: year in review renders all sections")
    test_year_review_no_baseline()
    print("PASS events: year in review skips without a baseline")
    test_year_review_retry()
    print("PASS events: failed year-in-review post is retried")
    test_anniversary()
    print("PASS events: server anniversary posts once per year")
    test_anniversary_under_a_year()
    print("PASS events: anniversary under a year is skipped")
    test_check_events_gating()
    print("PASS events: _check_events gates on channel + hour")
    test_reaction_cog()
    print("PASS events: reaction cog counts humans, skips DMs and bots")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass