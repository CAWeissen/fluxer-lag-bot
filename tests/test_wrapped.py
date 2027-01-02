"""Individual year-in-review ("wrapped") DMs: the !wrapped toggle, the
renderer, and the resumable delivery loop.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_wrapped.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_wrapped.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402
from fluxer.errors import Forbidden  # noqa: E402

from app import achievements, db, utils, wrapped  # noqa: E402

UTC = timezone.utc
GUILD = "900"
COVERED = 2027
LOCAL = datetime(2028, 1, 1, 12, 0, tzinfo=UTC)
ACH_NAME = achievements.ACHIEVEMENTS_BY_ID["night_owl"].name


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeCtx:
    def __init__(self, guild_id: str | None, author_id: str) -> None:
        self.guild_id = guild_id
        self.author = SimpleNamespace(id=author_id)
        self.replies: list[str] = []

    async def reply(self, content: str = "") -> None:
        self.replies.append(content)


class _FakeUser:
    def __init__(self, user_id: str, fail: Exception | None = None) -> None:
        self.id = user_id
        self.sent: list[str] = []
        self.fail = fail

    async def send(self, content: str = "", **kwargs) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append(content)


class _FakeBot:
    def __init__(self, users: dict[str, _FakeUser], guilds: list | None = None) -> None:
        self._users = users
        self.guilds = guilds or []

    async def fetch_user(self, user_id: str) -> _FakeUser:
        return self._users[str(user_id)]


class _FakeGuild:
    def __init__(self, guild_id: str, member_ids: list[str]) -> None:
        self.id = guild_id
        self.name = "LAG"
        self._member_ids = member_ids

    async def fetch_members(self, *, limit: int = 100, after: int | None = None):
        ids = [i for i in self._member_ids if after is None or int(i) > after]
        return [SimpleNamespace(user=SimpleNamespace(id=i)) for i in ids[:limit]]


# ---------------------------------------------------------------------------
# !wrapped toggle
# ---------------------------------------------------------------------------


async def _toggle_flow() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.wrapped")
    guild = "910"

    # First run opts in, second opts out.
    ctx = _FakeCtx(guild, "55")
    await bot._invoke_command(bot._commands["wrapped"], ctx, "")
    assert db.is_wrapped_opted_in(guild, "55")
    assert "🎁" in ctx.replies[-1]

    await bot._invoke_command(bot._commands["wrapped"], ctx, "")
    assert not db.is_wrapped_opted_in(guild, "55")
    assert "👍" in ctx.replies[-1]

    # Stray arguments show the usage and do NOT toggle.
    await bot._invoke_command(bot._commands["wrapped"], ctx, "optin")
    assert not db.is_wrapped_opted_in(guild, "55")
    assert "!wrapped" in ctx.replies[-1]

    # Server-only.
    ctx = _FakeCtx(None, "55")
    await bot._invoke_command(bot._commands["wrapped"], ctx, "")
    assert "server" in ctx.replies[-1].lower()


# ---------------------------------------------------------------------------
# Renderer (pure)
# ---------------------------------------------------------------------------


def _empty_stats() -> dict:
    return {
        "messages": 0,
        "xp": 0,
        "level_delta": 0,
        "level_end": None,
        "top_channel": None,
        "voice_seconds": 0.0,
        "stream_seconds": 0.0,
        "longest_call_seconds": 0.0,
        "longest_call_started": None,
        "streak": 0,
        "achievements": [],
        "reactions_total": 0,
        "top_reactions": [],
        "top_message": None,
    }


def test_renderer():
    tz = utils.resolve_tz("UTC")

    # Empty stats: header + zeroed chat line + footer; everything else omitted.
    out = wrapped.render_wrapped_review(COVERED, _empty_stats(), tz)
    assert f"Your {COVERED} in Review" in out
    assert "0 messages" in out
    assert "Most active" not in out
    assert "Longest call" not in out
    assert "streak" not in out
    assert "!wrapped" in out  # opt-out footer

    # Full stats.
    stats = _empty_stats()
    stats.update(
        {
            "messages": 90,
            "xp": 900,
            "level_delta": 4,
            "level_end": 5,
            "top_channel": ("123456789", 3),
            "voice_seconds": 7200.0,
            "stream_seconds": 3600.0,
            "longest_call_seconds": 7200.0,
            "longest_call_started": "2027-06-01T10:00:00+00:00",
            "streak": 3,
            "achievements": ["Night Owl", "Early Bird"],
            "reactions_total": 2,
            "top_reactions": [{"emoji_display": "😂", "count": 2}],
            "top_message": ("hello world", 5),
        }
    )
    out = wrapped.render_wrapped_review(COVERED, stats, tz)
    assert "💬 **90 messages** · **900 XP** earned · Level 1 → 5" in out
    assert "📺 Most active in <#123456789> — 3 messages" in out
    assert "🎤 **2h** in voice · 🎥 **1h** streaming" in out
    assert "📞 Longest call: **2h** (Jun 1)" in out
    assert "🔥 Longest streak: **3 days**" in out
    assert f"🏅 **2 achievements** unlocked — {ACH_NAME}, Early Bird" in out
    assert "😜 **2 reactions** given — top: 😂 ×2" in out
    assert '🌟 Top message (5 reactions): "hello world"' in out

    # Long quotes are truncated; newlines collapsed.
    stats["top_message"] = ("x" * 200 + "\nsecond line", 1)
    out = wrapped.render_wrapped_review(COVERED, stats, tz)
    assert "…" in out
    assert "\nsecond line" not in out


# ---------------------------------------------------------------------------
# Delivery loop
# ---------------------------------------------------------------------------


def _seed(guild: str) -> None:
    # Chat deltas for user 1: baseline 100xp/lvl1/10msg -> end 1000xp/lvl5/100msg.
    db.record_xp_message("1", guild, xp=100, level=1, messages=10, last_xp_gain_at=None)
    db.snapshot_monthly_stats(guild, "2027-01")
    db.record_xp_message("1", guild, xp=1000, level=5, messages=100, last_xp_gain_at=None)
    db.snapshot_monthly_stats(guild, "2028-01")

    # Voice: user 1 a 2h call with a 1h stream sub-session.
    sid = db.open_voice_session(guild, "1", "chanA", "voice", "2027-06-01T10:00:00+00:00")
    db.close_voice_session(sid, "2027-06-01T12:00:00+00:00")
    sid = db.open_voice_session(guild, "1", "chanA", "stream", "2027-06-01T10:00:00+00:00")
    db.close_voice_session(sid, "2027-06-01T11:00:00+00:00")

    # Messages: 3 in chanA + 1 in chanB on four consecutive days (streak counts
    # any-channel days -> 4; top channel is still chanA). The first message got
    # 5 reaction-adds -> top message.
    msgs = [
        ("5001", "chanA", "2027-06-01T10:00:00+00:00", "hello world"),
        ("5002", "chanA", "2027-06-02T10:00:00+00:00", "day two"),
        ("5003", "chanA", "2027-06-03T10:00:00+00:00", "day three"),
        ("5004", "chanB", "2027-06-04T10:00:00+00:00", "elsewhere"),
    ]
    for mid, chan, ts, content in msgs:
        db.log_message(mid, guild, "1", chan, ts, content)
    for _ in range(5):
        db.record_message_reaction(guild, "5001")

    # Reactions given + an achievement, both in 2027.
    db.record_reaction_given(guild, "1", COVERED, "😂", "😂")
    db.record_reaction_given(guild, "1", COVERED, "😂", "😂")
    db.record_achievement("1", guild, "night_owl", "2027-05-01T00:00:00+00:00")

    # Opt-ins: 1 (member, happy path), 2 (left), 3 (DMs closed), 4 (transient).
    for uid in ("1", "2", "3", "4"):
        db.set_wrapped_optin(guild, uid, True)


async def _delivery_flow() -> None:
    db.init_db()
    _seed(GUILD)
    wrapped._DM_PACING_SECONDS = 0.0  # keep the test fast

    users = {
        "1": _FakeUser("1"),
        "3": _FakeUser("3", fail=Forbidden(403, "FORBIDDEN", "DMs closed")),
        "4": _FakeUser("4", fail=RuntimeError("transient")),
        "5": _FakeUser("5"),  # member, not opted in
    }
    bot = _FakeBot(users)
    guild = _FakeGuild(GUILD, member_ids=["1", "3", "4", "5"])  # 2 left

    handled = await wrapped.send_wrapped_dms(bot, guild, LOCAL)
    assert handled == 2  # user 1 delivered + user 3 permanently skipped

    # User 1 got the full review.
    msg = users["1"].sent[0]
    assert f"Your {COVERED} in Review" in msg
    assert "💬 **90 messages** · **900 XP** earned · Level 1 → 5" in msg
    assert "📺 Most active in <#chanA> — 3 messages" in msg
    assert "🎤 **2h** in voice · 🎥 **1h** streaming" in msg
    assert "📞 Longest call: **2h** (Jun 1)" in msg
    assert "🔥 Longest streak: **4 days**" in msg
    assert f"🏅 **1 achievements** unlocked — {ACH_NAME}" in msg
    assert "😜 **2 reactions** given — top: 😂 ×2" in msg
    assert '🌟 Top message (5 reactions): "hello world"' in msg
    assert db.wrapped_dm_sent(GUILD, "1", COVERED)

    # User 3 (DMs closed) is marked — no year-long retry.
    assert users["3"].sent == []
    assert db.wrapped_dm_sent(GUILD, "3", COVERED)

    # User 4 (transient failure) is NOT marked; user 2 (left) never contacted.
    assert not db.wrapped_dm_sent(GUILD, "4", COVERED)
    assert not db.wrapped_dm_sent(GUILD, "2", COVERED)

    # Second pass: only user 4 retries (and succeeds once the failure clears);
    # user 1 is not re-sent.
    users["4"].fail = None
    handled = await wrapped.send_wrapped_dms(bot, guild, LOCAL)
    assert handled == 1
    assert len(users["1"].sent) == 1
    assert len(users["4"].sent) == 1
    assert db.wrapped_dm_sent(GUILD, "4", COVERED)


# ---------------------------------------------------------------------------
# Scheduler integration: wrapped DMs don't need an announcements channel
# ---------------------------------------------------------------------------


async def _check_events_without_channel() -> None:
    from app import scheduler

    db.init_db()
    wrapped._DM_PACING_SECONDS = 0.0  # keep the test fast
    _seed("920")  # user 1 seeded + opted in (2/3/4 opted in too, but not members)
    users = {"1": _FakeUser("1")}
    guild = _FakeGuild("920", member_ids=["1"])
    bot = _FakeBot(users, guilds=[guild])

    # Jan 1 at noon, no guild settings (no announcements channel configured).
    await scheduler._check_events(bot, now_utc=LOCAL)

    assert len(users["1"].sent) == 1
    assert "Your 2027 in Review" in users["1"].sent[0]
    assert db.wrapped_dm_sent("920", "1", COVERED)


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


def test_toggle():
    asyncio.run(_toggle_flow())


def test_renderer_runner():
    test_renderer()


def test_delivery():
    asyncio.run(_delivery_flow())


def test_check_events_without_channel():
    asyncio.run(_check_events_without_channel())


if __name__ == "__main__":
    test_toggle()
    print("PASS wrapped: !wrapped toggles opt-in/opt-out")
    test_renderer_runner()
    print("PASS wrapped: renderer shows all lines, omits empty ones")
    test_delivery()
    print("PASS wrapped: delivery loop (dedupe, Forbidden, transient retry, ex-members)")
    test_check_events_without_channel()
    print("PASS wrapped: DMs go out even without an announcements channel")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass