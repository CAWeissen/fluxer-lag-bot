"""Tests for Phase 7 voice tracking.

Covers the pure helpers (session_seconds, voice_seconds_by_kind) and the
cog's session logic — join/move/leave/stream — against a throwaway DB, driven
by real fluxer.VoiceState objects.

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_voice.py`).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules.
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_voice.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402

import app.cogs.voice as voice_mod  # noqa: E402
from app import config, db, utils  # noqa: E402

GUILD = "1"
UID = "42"
CH_A = "100"
CH_B = "200"
AFK_CH = "999"  # only meaningful when config.AFK_CHANNEL_ID is set to it


# -- helpers ------------------------------------------------------------------


def _vs(user_id: str, channel_id: str | None, *, stream: bool = False,
        guild_id: str | None = GUILD) -> fluxer.VoiceState:
    return fluxer.VoiceState(
        user_id=user_id, guild_id=guild_id, channel_id=channel_id,
        self_stream=stream,
    )


def _make_cog() -> voice_mod.VoiceCog:
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    return voice_mod.VoiceCog(bot)


def _backdate(kind: str, seconds: float, user_id: str = UID) -> None:
    row = db.get_open_voice_session(GUILD, user_id, kind)
    assert row is not None, f"no open {kind} session to backdate"
    started = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    conn = db.get_connection()
    try:
        conn.execute(
            "UPDATE voice_sessions SET started_at = ? WHERE id = ?",
            (started, row["id"]),
        )
        conn.commit()
    finally:
        conn.close()


def _open_rows(user_id: str = UID) -> list:
    return db.get_voice_sessions(GUILD, user_id=user_id)


def _open_kinds(user_id: str = UID) -> list[str]:
    return sorted(
        s["kind"] for s in db.get_open_voice_sessions(GUILD)
        if str(s["user_id"]) == user_id
    )


def _duration(row) -> float:
    return utils.session_seconds(row["started_at"], row["ended_at"],
                                 datetime.now(timezone.utc))


# -- pure helpers --------------------------------------------------------------


def test_session_seconds():
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    started = "2026-12-29T11:00:00+00:00"
    assert utils.session_seconds(started, "2026-12-29T11:30:00+00:00", now) == 1800
    # Open session: measured up to `now`.
    assert utils.session_seconds(started, None, now) == 3600
    # Clock skew: never negative.
    future = "2027-01-01T00:00:00+00:00"
    assert utils.session_seconds(future, None, now) == 0.0


# -- cog session logic ----------------------------------------------------------


# Each scenario uses a distinct user id: they share one throwaway DB, and the
# row-count assertions below are only meaningful when scoped to one user.
UID_JOIN = "42"
UID_LEAVE = "101"
UID_MOVE = "102"
UID_MUTE = "103"
UID_STREAM = "104"
UID_STREAM_MOVE = "105"
UID_ORPHAN = "106"
UID_VOICE_XP = "107"
UID_VOICE_XP_SHORT = "108"
UID_DISCONNECT = "109"
UID_AFK = "110"
UID_ORPHAN_XP = "111"
UID_VOICE_XP_MOVE = "112"


async def _join_and_duplicate_event():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_JOIN, CH_A))
    assert _open_kinds(UID_JOIN) == ["voice"]
    row = db.get_open_voice_session(GUILD, UID_JOIN, "voice")
    assert str(row["channel_id"]) == CH_A

    # Resent state (e.g. gateway resume) must not duplicate the session.
    await cog.on_voice_state_update(_vs(UID_JOIN, CH_A))
    voices = [s for s in _open_rows(UID_JOIN) if s["kind"] == "voice"]
    assert len(voices) == 1 and voices[0]["ended_at"] is None


async def _mute_toggle_is_noop():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_MUTE, CH_A))
    await cog.on_voice_state_update(_vs(UID_MUTE, CH_A))  # same channel, same flags
    voices = [s for s in _open_rows(UID_MUTE) if s["kind"] == "voice"]
    assert len(voices) == 1, f"expected 1 voice row, got {len(voices)}"
    assert db.get_open_voice_session(GUILD, UID_MUTE, "stream") is None


async def _move_reopens_session():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_MOVE, CH_A))
    _backdate("voice", 60, UID_MOVE)
    await cog.on_voice_state_update(_vs(UID_MOVE, CH_B))

    rows = _open_rows(UID_MOVE)
    voices = [s for s in rows if s["kind"] == "voice"]
    assert len(voices) == 2, f"expected 2 voice rows, got {len(voices)}"  # old + new
    closed = [s for s in voices if s["ended_at"] is not None]
    opened = [s for s in voices if s["ended_at"] is None]
    assert len(closed) == 1 and len(opened) == 1
    assert str(closed[0]["channel_id"]) == CH_A
    assert str(opened[0]["channel_id"]) == CH_B
    assert abs(_duration(closed[0]) - 60) <= 3


async def _leave_closes_everything():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_LEAVE, CH_A))
    await cog.on_voice_state_update(_vs(UID_LEAVE, CH_A, stream=True))
    _backdate("voice", 90, UID_LEAVE)
    _backdate("stream", 90, UID_LEAVE)
    await cog.on_voice_state_update(_vs(UID_LEAVE, None))  # left voice

    assert _open_kinds(UID_LEAVE) == []
    rows = _open_rows(UID_LEAVE)
    for kind, seconds in (("voice", 90), ("stream", 90)):
        row = [s for s in rows if s["kind"] == kind][0]
        assert row["ended_at"] is not None
        assert abs(_duration(row) - seconds) <= 3


async def _stream_sub_sessions():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_STREAM, CH_A))
    assert _open_kinds(UID_STREAM) == ["voice"]

    await cog.on_voice_state_update(_vs(UID_STREAM, CH_A, stream=True))
    assert _open_kinds(UID_STREAM) == ["stream", "voice"]

    await cog.on_voice_state_update(_vs(UID_STREAM, CH_A, stream=False))
    assert _open_kinds(UID_STREAM) == ["voice"]  # stream closed, voice untouched


async def _stream_survives_move():
    cog = _make_cog()
    await cog.on_voice_state_update(_vs(UID_STREAM_MOVE, CH_A))
    await cog.on_voice_state_update(_vs(UID_STREAM_MOVE, CH_A, stream=True))
    _backdate("voice", 60, UID_STREAM_MOVE)
    _backdate("stream", 60, UID_STREAM_MOVE)

    # Move while streaming: both sub-sessions roll into the new channel.
    await cog.on_voice_state_update(_vs(UID_STREAM_MOVE, CH_B, stream=True))
    assert _open_kinds(UID_STREAM_MOVE) == ["stream", "voice"]

    open_voice = db.get_open_voice_session(GUILD, UID_STREAM_MOVE, "voice")
    open_stream = db.get_open_voice_session(GUILD, UID_STREAM_MOVE, "stream")
    assert str(open_voice["channel_id"]) == CH_B
    assert str(open_stream["channel_id"]) == CH_B
    closed = [s for s in _open_rows(UID_STREAM_MOVE) if s["ended_at"] is not None]
    assert len(closed) == 2, f"expected 2 closed rows, got {len(closed)}"
    for row in closed:
        assert abs(_duration(row) - 60) <= 3


async def _orphan_cleanup():
    cog = _make_cog()
    before = len(db.get_open_voice_sessions(GUILD))

    await cog.on_voice_state_update(_vs(UID_ORPHAN, CH_A))
    await cog.on_voice_state_update(_vs(UID_ORPHAN, CH_A, stream=True))

    # cog_load is the real startup path: it closes everything left open.
    await cog.cog_load()
    assert _open_kinds(UID_ORPHAN) == []
    assert len(db.get_open_voice_sessions(GUILD)) == before


async def _load_levels_and_voice(bot) -> voice_mod.VoiceCog:
    """Load both cogs with fetch_user stubbed out (DMs skipped, XP still
    recorded) and return the voice cog."""
    await bot.load_extension("app.cogs.levels")
    await bot.load_extension("app.cogs.voice")

    async def _no_fetch(user_id):
        raise RuntimeError("not connected")

    bot.fetch_user = _no_fetch
    return bot.get_cog("VoiceCog")


def _make_bot() -> fluxer.Bot:
    return fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())


async def _unlock_on_disconnect():
    """Voice/stream tiers unlock when the session ends, not just on messages."""
    config.VOICE_XP_PER_MINUTE = 0  # isolate the achievement math here
    voice = await _load_levels_and_voice(_make_bot())

    # Join and go live; backdate both sessions past the thresholds.
    await voice.on_voice_state_update(_vs(UID_DISCONNECT, CH_A))
    await voice.on_voice_state_update(_vs(UID_DISCONNECT, CH_A, stream=True))
    _backdate("voice", 2 * 3600, UID_DISCONNECT)
    _backdate("stream", 2 * 3600, UID_DISCONNECT)

    # Nothing earned while still connected.
    assert db.get_earned_achievements(UID_DISCONNECT, GUILD) == set()

    # Disconnect: mic_check (2h voice) + newcomer (1h stream) unlock now.
    await voice.on_voice_state_update(_vs(UID_DISCONNECT, None))
    earned = db.get_earned_achievements(UID_DISCONNECT, GUILD)
    assert {"mic_check", "newcomer"} <= earned
    assert "phoning_it_in" not in earned  # 10h tier not reached

    # Award XP persisted: mic_check base 10 + newcomer base 12 at level 0.
    row = db.get_xp(UID_DISCONNECT, GUILD)
    assert row is not None and row["xp"] == 22


def test_cog_unlock_on_disconnect():
    _run(_unlock_on_disconnect)


# -- voice XP + AFK exclusion ---------------------------------------------------


async def _voice_xp_on_disconnect():
    """Voice time converts to XP when the session ends (full minutes only)."""
    config.VOICE_XP_PER_MINUTE = 1
    voice = await _load_levels_and_voice(_make_bot())

    await voice.on_voice_state_update(_vs(UID_VOICE_XP, CH_A))
    _backdate("voice", 65 * 60, UID_VOICE_XP)

    # Still connected: nothing awarded yet.
    row = db.get_xp(UID_VOICE_XP, GUILD)
    assert row is None or row["xp"] == 0

    await voice.on_voice_state_update(_vs(UID_VOICE_XP, None))
    row = db.get_xp(UID_VOICE_XP, GUILD)
    assert row is not None and row["xp"] == 65, row["xp"] if row else None

    # A sub-minute session earns nothing (floored per minute).
    await voice.on_voice_state_update(_vs(UID_VOICE_XP_SHORT, CH_A))
    _backdate("voice", 59, UID_VOICE_XP_SHORT)
    await voice.on_voice_state_update(_vs(UID_VOICE_XP_SHORT, None))
    row = db.get_xp(UID_VOICE_XP_SHORT, GUILD)
    assert row is None or row["xp"] == 0


async def _voice_xp_on_move():
    """Moving channels banks the XP for the finished leg only."""
    config.VOICE_XP_PER_MINUTE = 1
    voice = await _load_levels_and_voice(_make_bot())

    await voice.on_voice_state_update(_vs(UID_VOICE_XP_MOVE, CH_A))
    _backdate("voice", 30 * 60, UID_VOICE_XP_MOVE)
    await voice.on_voice_state_update(_vs(UID_VOICE_XP_MOVE, CH_B))  # move: banks 30

    row = db.get_xp(UID_VOICE_XP_MOVE, GUILD)
    assert row is not None and row["xp"] == 30
    # The new leg is still under a minute at disconnect: no extra XP.
    await voice.on_voice_state_update(_vs(UID_VOICE_XP_MOVE, None))
    row = db.get_xp(UID_VOICE_XP_MOVE, GUILD)
    assert row is not None and row["xp"] == 30


async def _afk_channel_earns_nothing():
    """AFK-channel time earns no XP and opens no session."""
    config.VOICE_XP_PER_MINUTE = 1
    config.AFK_CHANNEL_ID = AFK_CH
    voice = await _load_levels_and_voice(_make_bot())

    # Joining AFK directly: no session is recorded at all.
    await voice.on_voice_state_update(_vs(UID_AFK, AFK_CH))
    assert db.get_open_voice_session(GUILD, UID_AFK, "voice") is None
    await voice.on_voice_state_update(_vs(UID_AFK, None))  # leave AFK
    assert db.get_xp(UID_AFK, GUILD) is None

    # Normal -> AFK: the normal leg banks, the AFK stay is ignored.
    await voice.on_voice_state_update(_vs(UID_AFK, CH_A))
    _backdate("voice", 45 * 60, UID_AFK)
    await voice.on_voice_state_update(_vs(UID_AFK, AFK_CH))
    row = db.get_xp(UID_AFK, GUILD)
    assert row is not None and row["xp"] == 45
    assert db.get_open_voice_session(GUILD, UID_AFK, "voice") is None

    # Park in AFK "for hours", then leave: still 45 XP.
    await voice.on_voice_state_update(_vs(UID_AFK, None))
    row = db.get_xp(UID_AFK, GUILD)
    assert row is not None and row["xp"] == 45


async def _orphan_xp_on_restart():
    """Sessions left open by a previous run still bank their XP at startup."""
    config.VOICE_XP_PER_MINUTE = 1
    voice = await _load_levels_and_voice(_make_bot())

    await voice.on_voice_state_update(_vs(UID_ORPHAN_XP, CH_A))
    _backdate("voice", 25 * 60, UID_ORPHAN_XP)

    await voice.cog_load()  # startup path: closes orphans, awards their XP
    row = db.get_xp(UID_ORPHAN_XP, GUILD)
    assert row is not None and row["xp"] == 25


def test_cog_voice_xp_on_disconnect():
    _run(_voice_xp_on_disconnect)


def test_cog_voice_xp_on_move():
    _run(_voice_xp_on_move)


def test_cog_afk_channel_earns_nothing():
    _run(_afk_channel_earns_nothing)


def test_cog_orphan_xp_on_restart():
    _run(_orphan_xp_on_restart)


async def _bot_is_not_tracked():
    from types import SimpleNamespace

    cog = _make_cog()

    # Gateway included a member payload marked as a bot -> skipped, no API call.
    member_state = fluxer.VoiceState(
        user_id="200", guild_id=GUILD, channel_id=CH_A,
        member=SimpleNamespace(user=SimpleNamespace(bot=True)),
    )
    await cog.on_voice_state_update(member_state)
    assert db.get_open_voice_session(GUILD, "200", "voice") is None

    # No member payload -> resolved via fetch_user (stubbed as a bot).
    async def _fetch_as_bot(user_id):
        return SimpleNamespace(bot=True)

    cog.bot.fetch_user = _fetch_as_bot
    await cog.on_voice_state_update(_vs("201", CH_A))
    assert db.get_open_voice_session(GUILD, "201", "voice") is None

    # A human (fetch says not-a-bot) is still tracked.
    async def _fetch_as_human(user_id):
        return SimpleNamespace(bot=False)

    cog.bot.fetch_user = _fetch_as_human
    await cog.on_voice_state_update(_vs("202", CH_A))
    assert db.get_open_voice_session(GUILD, "202", "voice") is not None


def test_cog_bot_is_not_tracked():
    _run(_bot_is_not_tracked)


def _reset_voice_sessions() -> None:
    """Empty the sessions table so each scenario starts hermetic (the
    scenarios share one DB and run in alphabetical order)."""
    conn = db.get_connection()
    try:
        conn.execute("DELETE FROM voice_sessions")
        conn.commit()
    finally:
        conn.close()


def _run(coro_fn) -> None:
    """Run one async scenario against a freshly initialized throwaway DB."""
    db.init_db()
    _reset_voice_sessions()
    # Scenarios may override these; reset so they can't leak between runs.
    config.VOICE_XP_PER_MINUTE = 1
    config.AFK_CHANNEL_ID = None
    asyncio.run(coro_fn())


def test_cog_join_and_duplicate_event():
    _run(_join_and_duplicate_event)


def test_cog_mute_toggle_is_noop():
    _run(_mute_toggle_is_noop)


def test_cog_move_reopens_session():
    _run(_move_reopens_session)


def test_cog_leave_closes_everything():
    _run(_leave_closes_everything)


def test_cog_stream_sub_sessions():
    _run(_stream_sub_sessions)


def test_cog_stream_survives_move():
    _run(_stream_survives_move)


def test_cog_orphan_cleanup():
    _run(_orphan_cleanup)


def test_voice_seconds_by_kind():
    """The pure helper the levels pipeline uses to total session time."""
    from datetime import datetime, timedelta, timezone as tz

    now = datetime.now(tz.utc)
    start = (now - timedelta(hours=2)).isoformat()
    end = (now - timedelta(hours=1)).isoformat()
    rows = [
        {"kind": "voice", "started_at": start, "ended_at": end},
        {"kind": "voice", "started_at": start, "ended_at": None},  # open
        {"kind": "stream", "started_at": start, "ended_at": None},
    ]
    totals = utils.voice_seconds_by_kind(rows)
    # voice: closed 1h + open ~2h = ~3h; stream: open ~2h
    assert abs(totals["voice"] - 3 * 3600) <= 5
    assert abs(totals["stream"] - 2 * 3600) <= 5


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {e}")
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass
    sys.exit(1 if failures else 0)