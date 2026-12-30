"""Achievement registry + award logic (pure — no DB/network, easy to test).

Achievements are defined in code, not stored as rows: each has an id, name,
description, and an XP rule. The levels cog builds an `AchievementState`
snapshot from the DB on every message and asks this module which achievements
are newly unlocked (including cascades — an award can raise the level enough
to unlock a level achievement, and so on).

XP rules:
- Night Owl / Early Bird grant a flat +100 XP (`flat_xp`).
- Everything else grants `base_xp * max(level, 1)` — a per-achievement base
  scaled by the recipient's level at the moment of unlock, so the reward stays
  ~base% of a level no matter how high they are.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from . import utils

# Safety bound on the unlock cascade. Levels only climb and achievements are
# one-time, so unlocks always terminate; this just caps pathological cases.
_MAX_CASCADES = 10

# Time-of-day windows (guild tz, half-open): Night Owl 00:00-04:00,
# Early Bird 04:00-07:00. Counts are cumulative across time.
NIGHT_OWL_THRESHOLD = 10
EARLY_BIRD_THRESHOLD = 10
TIME_OF_DAY_XP = 100

# Return of the King: gap (in days) from the previous message that counts as
# "coming back". OG: full years of membership.
RETURN_GAP_DAYS = 30
OG_YEARS = 1


@dataclass(frozen=True)
class Achievement:
    """One achievement: identity, flavor text, and its unlock predicate."""

    id: str
    name: str
    description: str
    emoji: str
    check: Callable[["AchievementState"], bool]
    base_xp: int = 0  # scaled award: base_xp * max(level, 1); 0 when flat_xp is set
    flat_xp: int = 0  # fixed award (Night Owl / Early Bird); 0 when base_xp is set


@dataclass
class AchievementState:
    """Snapshot of one user's progress, evaluated once per message."""

    level: int
    messages: int
    current_streak: int
    night_owl_messages: int
    early_bird_messages: int
    days_since_last_message: int | None  # None = first message ever
    years_since_join: int | None  # None = join date unknown
    voice_seconds: float = 0.0  # cumulative voice-call time (incl. streaming)
    stream_seconds: float = 0.0  # cumulative time spent streaming in voice
    earned: set[str] = field(default_factory=set)


def award_xp(achievement: Achievement, level: int) -> int:
    """XP granted for unlocking `achievement` at `level`."""
    if achievement.flat_xp:
        return achievement.flat_xp
    return achievement.base_xp * max(level, 1)


# -- predicates ---------------------------------------------------------------

def _level(n: int) -> Callable[[AchievementState], bool]:
    return lambda s: s.level >= n


def _messages(n: int) -> Callable[[AchievementState], bool]:
    return lambda s: s.messages >= n


def _streak(n: int) -> Callable[[AchievementState], bool]:
    return lambda s: s.current_streak >= n


def _voice_seconds(n: float) -> Callable[[AchievementState], bool]:
    return lambda s: s.voice_seconds >= n


def _stream_seconds(n: float) -> Callable[[AchievementState], bool]:
    return lambda s: s.stream_seconds >= n


# -- registry (display order: time-of-day, levels, volume, streaks, specials) --

ACHIEVEMENTS: list[Achievement] = [
    Achievement(
        "night_owl", "Night Owl",
        "Sent 10 messages between midnight and 4 AM.",
        "🦉", flat_xp=TIME_OF_DAY_XP,
        check=lambda s: s.night_owl_messages >= NIGHT_OWL_THRESHOLD,
    ),
    Achievement(
        "early_bird", "Early Bird",
        "Sent 10 messages between 4 AM and 7 AM.",
        "🐦", flat_xp=TIME_OF_DAY_XP,
        check=lambda s: s.early_bird_messages >= EARLY_BIRD_THRESHOLD,
    ),
    Achievement(
        "level_5", "Level 5", "Reached level 5.",
        "⭐", base_xp=5, check=_level(5),
    ),
    Achievement(
        "level_10", "Level 10", "Reached level 10.",
        "🌟", base_xp=10, check=_level(10),
    ),
    Achievement(
        "level_25", "Level 25", "Reached level 25.",
        "💫", base_xp=25, check=_level(25),
    ),
    Achievement(
        "level_50", "Level 50", "Reached level 50.",
        "🌠", base_xp=40, check=_level(50),
    ),
    Achievement(
        "level_100", "Level 100", "Reached level 100.",
        "💎", base_xp=60, check=_level(100),
    ),
    Achievement(
        "yapper", "Yapper", "Sent 100 messages.",
        "🗣️", base_xp=5, check=_messages(100),
    ),
    Achievement(
        "rambler", "Rambler", "Sent 250 messages.",
        "🥾", base_xp=6, check=_messages(250),
    ),
    Achievement(
        "blabberer", "Blabberer", "Sent 500 messages.",
        "🤓", base_xp=8, check=_messages(500),
    ),
    Achievement(
        "chatterbox", "Chatterbox", "Sent 750 messages.",
        "💬", base_xp=10, check=_messages(750),
    ),
    Achievement(
        "gossip_girl", "Gossip Girl", "Sent 1,000 messages.",
        "🤫", base_xp=12, check=_messages(1_000),
    ),
    Achievement(
        "talkoholic", "Talkoholic", "Sent 1,500 messages.",
        "📱", base_xp=15, check=_messages(1_500),
    ),
    Achievement(
        "yakkity_yak", "Yakkity-Yak", "Sent 2,500 messages.",
        "🦜", base_xp=18, check=_messages(2_500),
    ),
    Achievement(
        "verbacious", "Verbacious", "Sent 4,000 messages.",
        "📖", base_xp=22, check=_messages(4_000),
    ),
    Achievement(
        "verbomaniac", "Verbomaniac", "Sent 6,500 messages.",
        "📚", base_xp=26, check=_messages(6_500),
    ),
    Achievement(
        "talk_of_the_town", "Talk of the Town", "Sent 10,000 messages.",
        "📰", base_xp=30, check=_messages(10_000),
    ),
    # Voice-call time (voice sessions include streaming time).
    Achievement(
        "mic_check", "Mic Check", "Spent 2 hours in voice.",
        "🎤", base_xp=10, check=_voice_seconds(2 * 3600),
    ),
    Achievement(
        "phoning_it_in", "Phoning It In", "Spent 10 hours in voice.",
        "📞", base_xp=12, check=_voice_seconds(10 * 3600),
    ),
    Achievement(
        "regular_caller", "Regular Caller", "Spent 30 hours in voice.",
        "☎️", base_xp=15, check=_voice_seconds(30 * 3600),
    ),
    Achievement(
        "always_here", "Always Here", "Spent 100 hours in voice.",
        "🏠", base_xp=18, check=_voice_seconds(100 * 3600),
    ),
    Achievement(
        "guest_host", "Guest Host", "Spent 200 hours in voice.",
        "🎙️", base_xp=22, check=_voice_seconds(200 * 3600),
    ),
    Achievement(
        "podcaster", "Podcaster", "Spent 500 hours in voice.",
        "📻", base_xp=26, check=_voice_seconds(500 * 3600),
    ),
    Achievement(
        "wiretapped", "Wiretapped", "Spent 750 hours in voice.",
        "📡", base_xp=30, check=_voice_seconds(750 * 3600),
    ),
    Achievement(
        "lifeline", "Lifeline", "Spent 1,500 hours in voice.",
        "💓", base_xp=35, check=_voice_seconds(1_500 * 3600),
    ),
    Achievement(
        "speed_dial", "Speed Dial", "Spent 3,000 hours in voice.",
        "📟", base_xp=40, check=_voice_seconds(3_000 * 3600),
    ),
    Achievement(
        "voice_of_lag", "Voice of LAG", "Spent 5,000 hours in voice.",
        "🔊", base_xp=45, check=_voice_seconds(5_000 * 3600),
    ),
    # Streaming time (a subset of voice time; tracked via self_stream).
    Achievement(
        "newcomer", "Newcomer", "Streamed in voice for 1 hour.",
        "🎬", base_xp=12, check=_stream_seconds(3_600),
    ),
    Achievement(
        "fledgling", "Fledgling", "Streamed in voice for 5 hours.",
        "📺", base_xp=15, check=_stream_seconds(5 * 3600),
    ),
    Achievement(
        "breakout", "Breakout", "Streamed in voice for 20 hours.",
        "🚀", base_xp=18, check=_stream_seconds(20 * 3600),
    ),
    Achievement(
        "standout", "Standout", "Streamed in voice for 75 hours.",
        "✨", base_xp=22, check=_stream_seconds(75 * 3600),
    ),
    Achievement(
        "trendsetter", "Trendsetter", "Streamed in voice for 150 hours.",
        "📈", base_xp=26, check=_stream_seconds(150 * 3600),
    ),
    Achievement(
        "headliner", "Headliner", "Streamed in voice for 300 hours.",
        "🎪", base_xp=30, check=_stream_seconds(300 * 3600),
    ),
    Achievement(
        "star", "Star", "Streamed in voice for 500 hours.",
        "🏆", base_xp=35, check=_stream_seconds(500 * 3600),
    ),
    Achievement(
        "sensation", "Sensation", "Streamed in voice for 1,000 hours.",
        "⚡", base_xp=40, check=_stream_seconds(1_000 * 3600),
    ),
    Achievement(
        "visionary", "Visionary", "Streamed in voice for 2,000 hours.",
        "🔮", base_xp=45, check=_stream_seconds(2_000 * 3600),
    ),
    Achievement(
        "phenomenon", "Phenomenon", "Streamed in voice for 5,000 hours.",
        "🌌", base_xp=50, check=_stream_seconds(5_000 * 3600),
    ),
    Achievement(
        "streak_7", "7-Day Streak", "Chatted 7 days in a row.",
        "🔥", base_xp=5, check=_streak(7),
    ),
    Achievement(
        "streak_30", "30-Day Streak", "Chatted 30 days in a row.",
        "🔥", base_xp=20, check=_streak(30),
    ),
    Achievement(
        "streak_100", "100-Day Streak", "Chatted 100 days in a row.",
        "💪", base_xp=35, check=_streak(100),
    ),
    Achievement(
        "streak_365", "365-Day Streak", "Chatted 365 days in a row.",
        "🏅", base_xp=50, check=_streak(365),
    ),
    Achievement(
        "og", "OG", "Been in the server for over a year.",
        "🎂", base_xp=50,
        check=lambda s: s.years_since_join is not None and s.years_since_join >= OG_YEARS,
    ),
    Achievement(
        "return_of_the_king", "Return of the King",
        "Came back after 30+ days away.",
        "👑", base_xp=10,
        check=lambda s: (
            s.days_since_last_message is not None
            and s.days_since_last_message >= RETURN_GAP_DAYS
        ),
    ),
]

ACHIEVEMENTS_BY_ID: dict[str, Achievement] = {a.id: a for a in ACHIEVEMENTS}


@dataclass(frozen=True)
class Unlock:
    """One achievement unlock and the XP it awarded (scaled at unlock time)."""

    achievement: Achievement
    xp: int


def resolve_unlocks(state: AchievementState, xp: int) -> tuple[list[Unlock], int]:
    """Resolve every newly unlocked achievement, including cascades.

    Takes the user's total XP *after* this message's gain, awards XP for each
    unlock (scaled by the level at the moment of unlock), and recomputes the
    level after each pass so an award can unlock further level achievements.

    Mutates `state` (adds to `earned`, updates `level`) and returns
    `(unlocks, final_total_xp)`, where each `Unlock` carries the achievement
    and the exact XP it granted. `unlocks` is empty when nothing new was earned.
    """
    unlocks: list[Unlock] = []
    total_xp = xp
    for _ in range(_MAX_CASCADES):
        newly = [
            a for a in ACHIEVEMENTS
            if a.id not in state.earned and a.check(state)
        ]
        if not newly:
            break
        for achievement in newly:
            state.earned.add(achievement.id)
            awarded = award_xp(achievement, state.level)
            unlocks.append(Unlock(achievement, awarded))
            total_xp += awarded
        state.level = utils.level_for_xp(total_xp)
    return unlocks, total_xp