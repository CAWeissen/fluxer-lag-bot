"""Tests for the streak helper (utils.update_streak).

Zero dependencies: run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_streaks.py`).
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import utils  # noqa: E402

TODAY = date(2026, 12, 28)


def test_first_message_starts_streak():
    assert utils.update_streak(0, 0, None, TODAY) == (1, 1, True)


def test_same_day_is_noop():
    # Already active today: current/longest untouched, changed=False.
    assert utils.update_streak(5, 9, TODAY, TODAY) == (5, 9, False)
    assert utils.update_streak(0, 0, TODAY, TODAY) == (0, 0, False)


def test_consecutive_day_increments():
    yesterday = date(2026, 12, 27)
    assert utils.update_streak(4, 9, yesterday, TODAY) == (5, 9, True)
    # longest grows when current surpasses it.
    assert utils.update_streak(9, 9, yesterday, TODAY) == (10, 10, True)


def test_grace_preserves_streak_without_increment():
    # Missed exactly one day (gap 2): streak survives, no increment.
    two_days_ago = date(2026, 12, 26)
    assert utils.update_streak(7, 7, two_days_ago, TODAY) == (7, 7, True)
    # Even a fresh streak of 1 is preserved through the grace gap.
    assert utils.update_streak(1, 1, two_days_ago, TODAY) == (1, 1, True)


def test_gap_of_three_resets_to_one():
    three_days_ago = date(2026, 12, 25)
    assert utils.update_streak(30, 30, three_days_ago, TODAY) == (1, 30, True)


def test_long_gap_resets_but_keeps_longest():
    long_ago = date(2025, 1, 1)
    assert utils.update_streak(100, 100, long_ago, TODAY) == (1, 100, True)


def test_grace_then_consecutive_continues():
    two_days_ago = date(2026, 12, 26)
    current, longest, _ = utils.update_streak(5, 5, two_days_ago, TODAY)
    assert (current, longest) == (5, 5)
    # Next day (gap 1 from today) increments from the preserved streak.
    assert utils.update_streak(current, longest, TODAY, TODAY) == (5, 5, False)
    tomorrow = date(2026, 12, 29)
    assert utils.update_streak(current, longest, TODAY, tomorrow) == (6, 6, True)


def test_reset_then_rebuild_longest():
    # Streak of 3 reset, rebuilt to 3 again: longest stays 3, then grows to 4.
    assert utils.update_streak(3, 3, date(2026, 12, 25), TODAY) == (1, 3, True)
    assert utils.update_streak(1, 3, date(2026, 12, 27), TODAY) == (2, 3, True)
    assert utils.update_streak(2, 3, TODAY, date(2026, 12, 29)) == (3, 3, True)
    assert utils.update_streak(3, 3, date(2026, 12, 28), date(2026, 12, 29)) == (4, 4, True)


def test_future_last_active_is_noop():
    # Clock skew / bad data: a "future" last_active must not corrupt the streak.
    assert utils.update_streak(5, 5, date(2027, 1, 1), TODAY) == (5, 5, False)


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
    sys.exit(1 if failures else 0)