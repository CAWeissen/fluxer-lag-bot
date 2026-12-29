"""Tests for the leveling feature's pure logic (utils) and DB layer.

Zero dependencies: run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_levels.py`).
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (config reads
# env at import time; load_dotenv does not override existing env vars).
_TEST_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_test_levels.db"
if _TEST_DB.exists():
    _TEST_DB.unlink()
os.environ["DATABASE_PATH"] = str(_TEST_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, utils  # noqa: E402


# ---------------------------------------------------------------------------
# Level curve
# ---------------------------------------------------------------------------


def test_xp_for_level_thresholds():
    assert utils.xp_for_level(0) == 0
    assert utils.xp_for_level(1) == 100
    assert utils.xp_for_level(2) == 400
    assert utils.xp_for_level(3) == 900
    assert utils.xp_for_level(10) == 10_000


def test_level_for_xp_boundaries():
    assert utils.level_for_xp(0) == 0
    assert utils.level_for_xp(99) == 0
    assert utils.level_for_xp(100) == 1
    assert utils.level_for_xp(399) == 1
    assert utils.level_for_xp(400) == 2
    assert utils.level_for_xp(899) == 2
    assert utils.level_for_xp(900) == 3
    assert utils.level_for_xp(10_000) == 10


def test_level_curve_matches_sqrt_definition():
    # level = floor(sqrt(xp / 100)) — cross-check the integer implementation
    # against the floating-point definition from PLAN.md over a broad sweep.
    import math

    rng = random.Random(42)
    for xp in list(range(0, 2_000)) + [rng.randrange(0, 1_000_000) for _ in range(500)]:
        expected = math.floor(math.sqrt(xp / 100))
        assert utils.level_for_xp(xp) == expected, xp


def test_level_and_xp_roundtrip():
    for level in range(0, 50):
        assert utils.level_for_xp(utils.xp_for_level(level)) == level


def test_xp_progress():
    # Level 2 (400..899): 550 XP -> 150 into level 2, next level at 900.
    assert utils.xp_progress(550) == (2, 150, 900)
    # Exactly on a threshold: 0 into the new level.
    assert utils.xp_progress(400) == (2, 0, 900)
    # Level 0: 50 XP -> 50 into level 0, next at 100.
    assert utils.xp_progress(50) == (0, 50, 100)


def test_roll_xp_gain_range():
    rng = random.Random(7)
    for _ in range(200):
        gain = utils.roll_xp_gain(rng)
        assert utils.XP_GAIN_MIN <= gain <= utils.XP_GAIN_MAX
    # Deterministic with a seeded RNG.
    assert utils.roll_xp_gain(random.Random(1)) == utils.roll_xp_gain(random.Random(1))


def test_negative_xp_rejected():
    try:
        utils.level_for_xp(-1)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for negative xp")


# ---------------------------------------------------------------------------
# Cooldown
# ---------------------------------------------------------------------------


def test_cooldown_elapsed():
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)

    # Never gained -> eligible.
    assert utils.cooldown_elapsed(None, now, 60) is True
    # Unparseable timestamp -> eligible (fail open).
    assert utils.cooldown_elapsed("not-a-timestamp", now, 60) is True
    # Naive timestamps are treated as UTC (no crash, sane comparison).
    assert utils.cooldown_elapsed("2026-12-28T11:59:30", now, 60) is False
    assert utils.cooldown_elapsed("2026-12-28T10:00:00", now, 60) is True
    # Just gained -> not eligible.
    assert utils.cooldown_elapsed(now.isoformat(), now, 60) is False
    assert utils.cooldown_elapsed((now - timedelta(seconds=59)).isoformat(), now, 60) is False
    # Exactly at the boundary -> eligible (>=).
    assert utils.cooldown_elapsed((now - timedelta(seconds=60)).isoformat(), now, 60) is True
    # Long ago -> eligible.
    assert utils.cooldown_elapsed((now - timedelta(hours=2)).isoformat(), now, 60) is True
    # Zero cooldown -> always eligible.
    assert utils.cooldown_elapsed(now.isoformat(), now, 0) is True


# ---------------------------------------------------------------------------
# DB layer (against the throwaway file from the header)
# ---------------------------------------------------------------------------


def test_xp_roundtrip():
    db.init_db()
    uid, gid = "111", "1"

    assert db.get_xp(uid, gid) is None

    db.record_xp_message(uid, gid, xp=0, level=0, messages=1, last_xp_gain_at=None)
    row = db.get_xp(uid, gid)
    assert row is not None
    assert (row["xp"], row["level"], row["messages"]) == (0, 0, 1)
    assert row["last_xp_gain_at"] is None

    # Second message with a gain.
    db.record_xp_message(
        uid, gid, xp=20, level=0, messages=2, last_xp_gain_at="2026-12-28T12:00:00+00:00"
    )
    row = db.get_xp(uid, gid)
    assert (row["xp"], row["level"], row["messages"]) == (20, 0, 2)

    # Upsert replaces, never duplicates.
    db.record_xp_message(
        uid, gid, xp=420, level=2, messages=3, last_xp_gain_at="2026-12-28T12:01:00+00:00"
    )
    rows = db.get_leaderboard(gid)
    assert len(rows) == 1
    assert (rows[0]["xp"], rows[0]["level"], rows[0]["messages"]) == (420, 2, 3)

    # Different guild -> separate row.
    db.record_xp_message(uid, "2", xp=999, level=3, messages=10, last_xp_gain_at=None)
    assert db.get_xp(uid, "2")["xp"] == 999
    assert db.get_xp(uid, gid)["xp"] == 420


def test_xp_rank_and_leaderboard():
    db.init_db()
    gid = "9"
    # Clean slate for this guild.
    conn = db.get_connection()
    conn.execute("DELETE FROM xp WHERE guild_id = ?", (gid,))
    conn.commit()
    conn.close()

    assert db.get_leaderboard(gid) == []
    assert db.get_xp_rank("1", gid) is None

    db.record_xp_message("1", gid, xp=50, level=0, messages=5, last_xp_gain_at=None)
    db.record_xp_message("2", gid, xp=420, level=2, messages=40, last_xp_gain_at=None)
    db.record_xp_message("3", gid, xp=150, level=1, messages=15, last_xp_gain_at=None)

    board = db.get_leaderboard(gid, limit=10)
    assert [r["user_id"] for r in board] == ["2", "3", "1"]  # level desc, then xp

    assert db.get_xp_rank("2", gid) == 1
    assert db.get_xp_rank("3", gid) == 2
    assert db.get_xp_rank("1", gid) == 3

    # Ties share the better rank.
    db.record_xp_message("4", gid, xp=420, level=2, messages=1, last_xp_gain_at=None)
    assert db.get_xp_rank("2", gid) == 1
    assert db.get_xp_rank("4", gid) == 1
    assert db.get_xp_rank("3", gid) == 3

    # Limit works.
    assert len(db.get_leaderboard(gid, limit=2)) == 2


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
    # Clean up the throwaway DB.
    try:
        os.unlink(os.environ["DATABASE_PATH"])
    except OSError:
        pass
    sys.exit(1 if failures else 0)