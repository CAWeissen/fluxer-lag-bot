"""Tests for the birthday feature's pure logic (utils) and DB layer.

Zero dependencies: run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_birthday.py`).
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (config reads
# env at import time; load_dotenv does not override existing env vars).
_TEST_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_test.db"
if _TEST_DB.exists():
    _TEST_DB.unlink()
os.environ["DATABASE_PATH"] = str(_TEST_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, utils  # noqa: E402


# ---------------------------------------------------------------------------
# parse_birthday_date
# ---------------------------------------------------------------------------


def test_parse_valid():
    assert utils.parse_birthday_date("03-14") == (3, 14, None)
    assert utils.parse_birthday_date("3-4") == (3, 4, None)
    assert utils.parse_birthday_date("12/31") == (12, 31, None)
    assert utils.parse_birthday_date("03.14") == (3, 14, None)
    assert utils.parse_birthday_date("03-14 1992") == (3, 14, 1992)
    assert utils.parse_birthday_date("02-29") == (2, 29, None)  # allowed without year
    assert utils.parse_birthday_date("02-29 2024") == (2, 29, 2024)  # 2024 is a leap year


def test_parse_invalid():
    for bad in [
        "",                    # empty
        "abc",                 # not a date
        "13-01",               # month out of range
        "00-10",               # month zero
        "04-31",               # April has 30 days
        "02-30",               # Feb never has 30 days
        "02-29 2027",          # 2027 is not a leap year
        "03-14 18",            # year not 4 digits
        "03-14 3000",          # year in the future
        "03-14 1899",          # year before 1900
        "03-14 1992 extra",    # too many tokens
        "03-14-20",            # not MM-DD
    ]:
        try:
            utils.parse_birthday_date(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad!r}")


def test_parse_future_year_capped_at_current():
    current = date.today().year
    # This year is always valid; next year is always rejected.
    assert utils.parse_birthday_date(f"06-01 {current}")[2] == current
    try:
        utils.parse_birthday_date(f"06-01 {current + 1}")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for future year")


# ---------------------------------------------------------------------------
# month_day_matches_today (birthdays + anniversaries)
# ---------------------------------------------------------------------------


def test_matches_exact_day():
    assert utils.month_day_matches_today(3, 14, date(2026, 3, 14)) is True
    assert utils.month_day_matches_today(3, 14, date(2026, 3, 15)) is False
    assert utils.month_day_matches_today(12, 31, date(2026, 1, 1)) is False


def test_feb29_rule():
    # Non-leap year: celebrated on Feb 28.
    assert utils.month_day_matches_today(2, 29, date(2027, 2, 28)) is True
    # Leap year: only on Feb 29 itself.
    assert utils.month_day_matches_today(2, 29, date(2028, 2, 29)) is True
    assert utils.month_day_matches_today(2, 29, date(2028, 2, 28)) is False
    # Never rolls to Mar 1.
    assert utils.month_day_matches_today(2, 29, date(2027, 3, 1)) is False


# ---------------------------------------------------------------------------
# age_as_of / format_month_day
# ---------------------------------------------------------------------------


def test_age_as_of():
    assert utils.age_as_of(None, 3, 14, date(2026, 3, 14)) is None
    assert utils.age_as_of(1992, 3, 14, date(2026, 3, 14)) == 34   # on the day
    assert utils.age_as_of(1992, 3, 14, date(2026, 3, 13)) == 33   # day before
    assert utils.age_as_of(1992, 3, 14, date(2026, 3, 15)) == 34   # day after


def test_format_month_day():
    assert utils.format_month_day(3, 14) == "March 14"
    assert utils.format_month_day(12, 1) == "December 1"


# ---------------------------------------------------------------------------
# DB layer (against the throwaway file from the header)
# ---------------------------------------------------------------------------


def test_birthday_roundtrip():
    db.init_db()
    uid = "999999999999999999"

    assert db.get_birthday(uid) is None
    db.set_birthday(uid, 3, 14, 1992)
    row = db.get_birthday(uid)
    assert row is not None
    assert (row["month"], row["day"], row["year"]) == (3, 14, 1992)
    assert row["last_announced_year"] is None

    db.mark_birthday_announced(uid, 2026)
    assert db.get_birthday(uid)["last_announced_year"] == 2026

    # Re-setting clears the announced marker.
    db.set_birthday(uid, 3, 15)
    row = db.get_birthday(uid)
    assert (row["month"], row["day"], row["year"]) == (3, 15, None)
    assert row["last_announced_year"] is None

    assert db.clear_birthday(uid) is True
    assert db.clear_birthday(uid) is False  # second delete is a no-op
    assert db.get_birthday(uid) is None


def test_guild_settings_upsert_and_whitelist():
    db.init_db()
    gid = "123456789012345678"

    assert db.get_guild_settings(gid) is None
    db.set_guild_setting(gid, "birthday_channel_id", "555")
    row = db.get_guild_settings(gid)
    assert row["birthday_channel_id"] == "555"
    assert row["prefix"] == "!"  # schema default

    # Upsert updates in place, keeps other columns.
    db.set_guild_setting(gid, "birthday_channel_id", "666")
    row = db.get_guild_settings(gid)
    assert row["birthday_channel_id"] == "666"

    # Unknown columns are rejected (no SQL interpolation).
    try:
        db.set_guild_setting(gid, "guild_id; DROP TABLE guild_settings; --", "x")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for unknown column")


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