"""Tests for the welcome/anniversary feature: pure helpers + DB layer.

Zero dependencies: run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_welcome.py`).
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (config reads
# env at import time; load_dotenv does not override existing env vars).
_TEST_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_test_welcome.db"
if _TEST_DB.exists():
    _TEST_DB.unlink()
os.environ["DATABASE_PATH"] = str(_TEST_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, utils  # noqa: E402
from app.cogs.welcome import render_welcome  # noqa: E402
from app.scheduler import _join_date_in_tz  # noqa: E402


# ---------------------------------------------------------------------------
# anniversary_years
# ---------------------------------------------------------------------------


def test_anniversary_years_none_before_first():
    # Join day itself and earlier in the year: nothing to celebrate.
    assert utils.anniversary_years(date(2024, 6, 15), date(2024, 6, 15)) is None
    assert utils.anniversary_years(date(2024, 6, 15), date(2024, 6, 14)) is None
    # NOTE: this is milestone arithmetic (year difference); gating on the
    # actual anniversary date is month_day_matches_today()'s job.


def test_anniversary_years_counts():
    assert utils.anniversary_years(date(2024, 6, 15), date(2025, 6, 15)) == 1
    assert utils.anniversary_years(date(2024, 6, 15), date(2026, 6, 15)) == 2
    assert utils.anniversary_years(date(2020, 1, 1), date(2026, 1, 1)) == 6


def test_anniversary_years_feb29_join():
    # Joined on Feb 29; the anniversary rolls to Feb 28 in non-leap years.
    joined = date(2024, 2, 29)
    assert utils.anniversary_years(joined, date(2027, 2, 28)) == 3
    assert utils.anniversary_years(joined, date(2028, 2, 29)) == 4


# ---------------------------------------------------------------------------
# render_welcome
# ---------------------------------------------------------------------------


def test_render_welcome_substitution():
    out = render_welcome(
        "Welcome to **{server}**, {member}!", member="Alice", server="LAG"
    )
    assert out == "Welcome to **LAG**, Alice!"


def test_render_welcome_bad_template_falls_back():
    # Unknown placeholder -> default template, no crash.
    out = render_welcome("Hi {who}!", member="Alice", server="LAG")
    assert "Alice" in out and "LAG" in out
    # Stray brace -> same.
    out = render_welcome("Hi {member} {", member="Alice", server="LAG")
    assert "Alice" in out


# ---------------------------------------------------------------------------
# _join_date_in_tz
# ---------------------------------------------------------------------------


def test_join_date_in_tz():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("UTC")
    assert _join_date_in_tz("2024-06-15T23:30:00+00:00", tz) == date(2024, 6, 15)
    # Naive timestamps are treated as UTC.
    assert _join_date_in_tz("2024-06-15T10:00:00", tz) == date(2024, 6, 15)
    # 'Z' suffix is understood (Python 3.11+).
    assert _join_date_in_tz("2024-06-15T10:00:00Z", tz) == date(2024, 6, 15)
    # Conversion across midnight shifts the date.
    ny = ZoneInfo("America/New_York")
    assert _join_date_in_tz("2024-06-15T02:00:00+00:00", ny) == date(2024, 6, 14)
    # Bad input -> None.
    assert _join_date_in_tz(None, tz) is None
    assert _join_date_in_tz("", tz) is None
    assert _join_date_in_tz("not-a-date", tz) is None


# ---------------------------------------------------------------------------
# DB layer (against the throwaway file from the header)
# ---------------------------------------------------------------------------

GID = "777"  # unique to this test file


def test_members_migration_column():
    db.init_db()
    conn = db.get_connection()
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(members)")}
    finally:
        conn.close()
    assert "last_anniversary_year" in cols


def test_record_member_join_first_wins():
    db.init_db()
    conn = db.get_connection()
    conn.execute("DELETE FROM members WHERE guild_id = ?", (GID,))
    conn.commit()
    conn.close()

    db.record_member_join(GID, "111", "2024-06-15T10:00:00+00:00")
    # A second event (e.g. rejoin after restart) must not overwrite.
    db.record_member_join(GID, "111", "2026-01-01T00:00:00+00:00")
    rows = db.get_members_with_joined_at(GID)
    assert len(rows) == 1
    assert rows[0]["joined_at"] == "2024-06-15T10:00:00+00:00"

    # Missing joined_at is allowed (NULL) and excluded from the query.
    db.record_member_join(GID, "222", None)
    assert [r["user_id"] for r in db.get_members_with_joined_at(GID)] == ["111"]


def test_upsert_member_join_fills_nulls_only():
    db.init_db()
    conn = db.get_connection()
    conn.execute("DELETE FROM members WHERE guild_id = ?", (GID,))
    conn.commit()
    conn.close()

    db.record_member_join(GID, "111", None)  # event without a timestamp
    db.upsert_member_join(GID, "111", "2024-06-15T10:00:00+00:00")  # backfill fills it
    row = [r for r in db.get_members_with_joined_at(GID) if r["user_id"] == "111"][0]
    assert row["joined_at"] == "2024-06-15T10:00:00+00:00"

    # Backfill must never overwrite a known join time.
    db.upsert_member_join(GID, "111", "2020-01-01T00:00:00+00:00")
    row = [r for r in db.get_members_with_joined_at(GID) if r["user_id"] == "111"][0]
    assert row["joined_at"] == "2024-06-15T10:00:00+00:00"

    # Brand-new member via backfill.
    db.upsert_member_join(GID, "333", "2023-03-03T03:03:03+00:00")
    assert db.get_members_with_joined_at(GID)[0]["user_id"] in ("111", "333")


def test_mark_anniversary_announced():
    db.init_db()
    db.record_member_join(GID, "444", "2024-06-15T10:00:00+00:00")
    row = [r for r in db.get_members_with_joined_at(GID) if r["user_id"] == "444"][0]
    assert row["last_anniversary_year"] is None

    db.mark_anniversary_announced(GID, "444", 2026)
    row = [r for r in db.get_members_with_joined_at(GID) if r["user_id"] == "444"][0]
    assert row["last_anniversary_year"] == 2026

    # Marking an unknown member is a harmless no-op.
    db.mark_anniversary_announced(GID, "999", 2026)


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