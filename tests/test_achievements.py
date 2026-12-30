"""Tests for the achievement registry and award logic (app.achievements).

Zero dependencies: run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_achievements.py`).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import achievements as ach  # noqa: E402


def _state(**overrides) -> ach.AchievementState:
    base = dict(
        level=0, messages=0, current_streak=0,
        night_owl_messages=0, early_bird_messages=0,
        days_since_last_message=None, years_since_join=None,
        earned=set(),
    )
    base.update(overrides)
    return ach.AchievementState(**base)


# ---------------------------------------------------------------------------
# award_xp
# ---------------------------------------------------------------------------


def test_award_xp_flat_for_time_of_day():
    owl = ach.ACHIEVEMENTS_BY_ID["night_owl"]
    assert ach.award_xp(owl, 0) == 100
    assert ach.award_xp(owl, 50) == 100  # flat regardless of level


def test_award_xp_scaled_by_level():
    st7 = ach.ACHIEVEMENTS_BY_ID["streak_7"]
    assert ach.award_xp(st7, 9) == 45   # base 5 * level 9


def test_award_xp_scaled_uses_min_level_of_one():
    st7 = ach.ACHIEVEMENTS_BY_ID["streak_7"]
    assert ach.award_xp(st7, 0) == 5    # max(level, 1)
    assert ach.award_xp(st7, 1) == 5


# ---------------------------------------------------------------------------
# resolve_unlocks — basics
# ---------------------------------------------------------------------------


def test_no_unlocks_when_nothing_triggered():
    state = _state()
    unlocked, xp = ach.resolve_unlocks(state, 0)
    assert unlocked == []
    assert xp == 0
    assert state.earned == set()


def test_level_unlock():
    state = _state(level=5)
    unlocked, xp = ach.resolve_unlocks(state, 500)
    assert [u.achievement.id for u in unlocked] == ["level_5"]
    assert xp == 500 + 5 * 5  # base 5 * level 5
    assert "level_5" in state.earned


def test_message_ladder_unlocks_in_order():
    # At 750 messages the first four tiers (100/250/500/750) are earned, but
    # 1,000+ are not.
    state = _state(messages=750, level=0)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    ids = {u.achievement.id for u in unlocked}
    assert ids == {"yapper", "rambler", "blabberer", "chatterbox"}


def test_message_and_streak_unlocks_together():
    state = _state(messages=1_000, current_streak=7, level=3)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    ids = {u.achievement.id for u in unlocked}
    assert ids == {
        "yapper", "rambler", "blabberer", "chatterbox", "gossip_girl", "streak_7",
    }


def test_voice_ladder_unlocks_in_order():
    # 30h of voice earns the first three tiers (2h/10h/30h), not 100h+.
    state = _state(voice_seconds=30 * 3600, level=0)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    ids = {u.achievement.id for u in unlocked}
    assert ids == {"mic_check", "phoning_it_in", "regular_caller"}


def test_voice_ladder_threshold_is_inclusive():
    state = _state(voice_seconds=2 * 3600 - 1, level=0)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    assert unlocked == []
    state = _state(voice_seconds=2 * 3600, level=0)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    assert [u.achievement.id for u in unlocked] == ["mic_check"]


def test_stream_ladder_unlocks_in_order():
    # Streaming is checked independently of the voice total.
    state = _state(stream_seconds=75 * 3600, level=0)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    ids = {u.achievement.id for u in unlocked}
    assert ids == {"newcomer", "fledgling", "breakout", "standout"}


def test_time_of_day_flat_award():
    state = _state(night_owl_messages=10, level=2)
    unlocked, xp = ach.resolve_unlocks(state, 0)
    assert [u.achievement.id for u in unlocked] == ["night_owl"]
    assert xp == 100  # flat, not scaled by level 2


def test_og_and_return_of_the_king():
    state = _state(years_since_join=2, days_since_last_message=45, level=1)
    unlocked, _ = ach.resolve_unlocks(state, 0)
    ids = {u.achievement.id for u in unlocked}
    assert ids == {"og", "return_of_the_king"}


def test_not_yet_at_thresholds():
    # Just below every threshold: nothing unlocks.
    state = _state(
        level=4, messages=99, current_streak=6,
        night_owl_messages=9, early_bird_messages=9,
        days_since_last_message=29, years_since_join=0,
    )
    unlocked, _ = ach.resolve_unlocks(state, 0)
    assert unlocked == []


def test_already_earned_is_not_re_unlocked():
    state = _state(level=5, earned={"level_5"})
    unlocked, xp = ach.resolve_unlocks(state, 500)
    assert unlocked == []
    assert xp == 500  # no extra XP for an already-earned achievement


# ---------------------------------------------------------------------------
# cascades
# ---------------------------------------------------------------------------


def test_cascade_level_unlock_triggers_further_level_unlock():
    # Level 9, 4995 XP (level 10 needs 5000). streak_7 (base 5 * 9 = 45)
    # pushes XP over the level-10 threshold, which then unlocks level_10
    # (base 10 * 10 = 100) in a later pass.
    state = _state(level=9, current_streak=7, messages=0, earned={"level_5"})
    unlocked, xp = ach.resolve_unlocks(state, 4995)
    assert [u.achievement.id for u in unlocked] == ["streak_7", "level_10"]
    assert xp == 4995 + 45 + 100
    assert state.level == 10


def test_resolve_uses_level_at_unlock_moment():
    # streak_7 awarded while at level 9 -> 45 XP (not base 5).
    state = _state(level=9, current_streak=7, earned={"level_5"})
    _, xp = ach.resolve_unlocks(state, 0)
    assert xp == 45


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