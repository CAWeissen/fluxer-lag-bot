"""Small shared helpers used across cogs."""
from __future__ import annotations

import calendar
import logging
import math
import random
import re
from collections.abc import Iterable
from datetime import date, datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)

# LAG ping tiers: (upper bound in ms, label, emoji), evaluated low -> high.
PING_TIERS: list[tuple[float, str, str]] = [
    (20, "You live at the data center", "🟢"),
    (40, "Fiber-optic god", "🟢"),
    (60, "Buttery smooth", "🟢"),
    (90, "Totally playable", "🟢"),
    (120, "Could be better, could be worse", "🟡"),
    (150, "You're gonna miss some shots", "🟡"),
    (180, "It's rough out here", "🟡"),
    (210, "Just a little packet loss no big deal", "🟡"),
    (270, "I think you picked the wrong server region", "🟠"),
    (330, "Pretty big lag spikes, surely they will go away soon", "🟠"),
    (400, "Down here, lag is a way of life", "🟠"),
    (450, "It's practically unplayable", "🔴"),
    (float("inf"), "You are one with the LAG", "🔴"),
]


def roll_ping() -> tuple[int, str, str]:
    """Return a randomized (ping_ms, label, emoji) with LAG-flavored flavor text."""
    ms = random.randint(0, 500)
    for threshold, label, emoji in PING_TIERS:
        if ms < threshold:
            return ms, label, emoji
    # Unreachable: the final tier bound is infinite.
    return ms, PING_TIERS[-1][1], PING_TIERS[-1][2]


# Cheeky verdicts for !average — (headline, quip), randomly picked.
# LAG = League of Average Gamers, so everyone is some flavor of average.
AVERAGE_VERDICTS: list[tuple[str, str]] = [
    ("Below average", "Wow, they'll let just about anyone in here these days huh?"),
    ("Mildly below average", "But your potential is above average. Probably. We're keeping an eye on you."),
    ("Perfectly average", "The bell curve saw you and felt relieved — someone finally gets it"),
    ("Gold star average", "You're the control group this entire server measures itself against. Thank you for your service. 🫡"),
    ("Comfortably average", "Not the best, not the worst — you're the cozy middle"),
    ("Above average", "The bar was on the floor and you still cleared it. Honestly? Inspired."),
    ("Suspiciously above average", "In a League of Average Gamers, that might be a crime. Lawyer up."),
    ("Exceptionally average", "You've advanced past average into territory we don't have a word for yet. Congrats, I guess."),
    ("Mathematically average", "The algorithm rounded you to the mean and called it a work of art"),
    ("Peak average", "Scientists study you. Mostly they sigh, take notes, and rename the curve after you"),
    ("Average, with a chance of greatness", "Forecast says scattered moments of brilliance, mostly around 3 AM"),
    ("Impressively average", "You're practically extraordinary at being completely, utterly standard"),
    ("Möbius average", "So average it loops back around"),
    ("Regular average", "Middle of the road at pretty much everything"),
    ("Normal average", "It sounds __mean__ because it is...get it"),
    ("Confidently average", "Nobody can bring you down...or up"),
    ("Fabulously average", "Work it girl"),
    ("Jimmy Eat World average", "*It just takes some time, little girl, you're in the middle of the ride.*"),
    ("Honorable mention average", "Pretty damn good, just not good enough to medal"),
    ("Promisingly average", "You've got potential. Signed, your third grade teacher."),
    ("Unremarkably average", "There's nothing wrong with you, as far as we can tell"),
    ("Magic 8 Ball average", "Outlook not so good."),
    ("Baseline average", "The foundation we all build upon"),
    ("Average Joe", "Workin' hard and hardly workin'"),
    ("Participation trophy average", "You were there! You did a thing! That deserves something"),
    ("Famously average", "Your feats are well known, for better or for worse"),
    ("Professionally average", "Middle management suits you"),
]


def roll_average() -> tuple[str, str]:
    """Return a random (verdict, quip) pair for the !average command."""
    return random.choice(AVERAGE_VERDICTS)


def parse_args(content: str) -> list[str]:
    """Split a command message into its arguments.

    fluxer.py matches the prefix+command and hands us the raw Message, so
    argument parsing is manual. The first token is the command itself
    (e.g. ``!lag``); everything after it is returned.
    """
    parts = content.strip().split()
    return parts[1:]


# ---------------------------------------------------------------------------
# Birthday helpers (pure — no DB/network, so they are easy to test)
# ---------------------------------------------------------------------------

_BIRTHDAY_DATE_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})$")


def parse_birthday_date(text: str, *, today: date | None = None) -> tuple[int, int, int | None]:
    """Parse a birthday argument like ``03-14`` or ``03-14 1992``.

    Accepts ``-``, ``/`` or ``.`` as the month/day separator and 1- or
    2-digit month/day. The year is optional and must be a plausible 4-digit
    birth year (1900..current year). Raises ValueError with a friendly
    message on anything else.
    """
    today = today or date.today()
    parts = text.strip().split()
    if not parts:
        raise ValueError("Please give a date, like `03-14` (month-day).")
    if len(parts) > 2:
        raise ValueError("Too many arguments — use `MM-DD` or `MM-DD YYYY`.")

    match = _BIRTHDAY_DATE_RE.match(parts[0])
    if not match:
        raise ValueError(f"`{parts[0]}` is not a date — use `MM-DD` (e.g. `03-14`).")
    month, day = int(match.group(1)), int(match.group(2))

    year: int | None = None
    if len(parts) == 2:
        if not re.fullmatch(r"\d{4}", parts[1]):
            raise ValueError(f"`{parts[1]}` is not a 4-digit year.")
        year = int(parts[1])
        if not 1900 <= year <= today.year:
            raise ValueError(f"Year {year} is out of range (1900–{today.year}).")

    if not 1 <= month <= 12:
        raise ValueError(f"Month {month} is out of range (1-12).")
    # Without a year, validate against a leap year so Feb 29 is still allowed
    # (it is their birthday); with one, validate against that real year.
    ref_year = 2000 if year is None else year
    max_day = calendar.monthrange(ref_year, month)[1]
    if not 1 <= day <= max_day:
        raise ValueError(f"`{month:02d}-{day:02d}` is not a real calendar day.")

    return month, day, year


def month_day_matches_today(month: int, day: int, today: date) -> bool:
    """True if the given month/day falls on `today`.

    Generic "is this celebration due today" check, used for birthdays and
    join anniversaries alike. Feb 29 dates are celebrated on Feb 28 in
    non-leap years (and only on Feb 29 itself in leap years).
    """
    if (month, day) == (today.month, today.day):
        return True
    if (month, day) == (2, 29) and (today.month, today.day) == (2, 28):
        return not calendar.isleap(today.year)
    return False


def anniversary_years(joined: date, today: date) -> int | None:
    """The anniversary milestone number for `today`, or None if under a year.

    Callers should invoke this on an anniversary date (see
    month_day_matches_today): the milestone in year Y for someone who joined
    in year J is simply Y - J. For Feb 29 joiners celebrated on Feb 28 in
    non-leap years this counts the celebration itself (joined 2024-02-29 ->
    milestone 3 on 2027-02-28), matching the roll-over rule.
    """
    years = today.year - joined.year
    return years if years >= 1 else None


def format_month_day(month: int, day: int) -> str:
    """Render a month/day as e.g. ``March 14``."""
    return f"{calendar.month_name[month]} {day}"


def age_as_of(year: int | None, month: int, day: int, on: date) -> int | None:
    """Age someone turns on their birthday occurring on/before `on`.

    Returns None when the year is unknown (privacy option). If `on` is the
    birthday itself this is the age they turn that day; if `on` is earlier
    in the year than the birthday, it is the age they last turned.
    """
    if year is None:
        return None
    age = on.year - year
    if (on.month, on.day) < (month, day):
        age -= 1
    return age


# ---------------------------------------------------------------------------
# Leveling helpers (pure — no DB/network, so they are easy to test)
# ---------------------------------------------------------------------------

# XP per message when the cooldown has elapsed (discord.py-style random roll).
XP_GAIN_MIN = 15
XP_GAIN_MAX = 25

# XP needed to *reach* level N is 50 * N^2 (level 1 = 50, 2 = 200, 3 = 450...).
# Equivalently, level = floor(sqrt(xp / 50)).


def roll_xp_gain(rng: random.Random | None = None) -> int:
    """Random XP awarded for one message that passes the cooldown."""
    r = rng or random
    return r.randint(XP_GAIN_MIN, XP_GAIN_MAX)


def xp_for_level(level: int) -> int:
    """Total XP required to reach `level` (0 -> 0, 1 -> 50, 2 -> 200, ...)."""
    return 50 * level * level


def level_for_xp(xp: int) -> int:
    """Level reached at `xp` total XP: floor(sqrt(xp / 50)), computed exactly."""
    if xp < 0:
        raise ValueError("xp must be >= 0")
    return math.isqrt(xp // 50)


def xp_progress(xp: int) -> tuple[int, int, int]:
    """Split `xp` into (level, xp_into_current_level, xp_needed_for_next_level).

    `xp_into_current_level` counts from the level's threshold; the third value
    is the total XP required for the *next* level (useful for progress bars).
    """
    level = level_for_xp(xp)
    base = xp_for_level(level)
    return level, xp - base, xp_for_level(level + 1)


def cooldown_elapsed(last_xp_gain_at: str | None, now: datetime, cooldown_seconds: int) -> bool:
    """True if XP may be awarded again, based on the last-gain timestamp.

    `last_xp_gain_at` is an ISO-8601 UTC string (or None for "never"). A
    missing/unparseable timestamp counts as elapsed (award XP).
    """
    if not last_xp_gain_at:
        return True
    try:
        last = datetime.fromisoformat(last_xp_gain_at)
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (now - last).total_seconds() >= cooldown_seconds


# ---------------------------------------------------------------------------
# Streak helpers (pure — no DB/network, so they are easy to test)
# ---------------------------------------------------------------------------


def update_streak(
    current: int,
    longest: int,
    last_active: date | None,
    today: date,
) -> tuple[int, int, bool]:
    """Apply one day of activity to a streak.

    Returns ``(current, longest, changed)`` using the guild-timezone calendar:

    - no previous activity (``last_active is None``) → the streak starts at 1
    - ``today`` is the same day as ``last_active`` → no-op (already counted)
    - gap of 1 day → ``current += 1``
    - gap of 2 days (missed exactly one day) → **1-day grace:** the streak is
      preserved but does not increment
    - gap of 3+ days → the streak resets to 1

    ``longest`` tracks the all-time best. ``changed`` is False only for the
    same-day no-op, so callers can skip the DB write.
    """
    if last_active is None:
        return 1, max(longest, 1), True
    gap = (today - last_active).days
    if gap <= 0:
        # Same day (or clock skew): nothing to do.
        return current, longest, False
    if gap == 1:
        current += 1
    elif gap >= 3:
        current = 1
    # gap == 2: grace — preserve the streak, no increment.
    longest = max(longest, current)
    return current, longest, True


# ---------------------------------------------------------------------------
# Timezone helpers (shared by the leveling/achievement pipeline)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=None)
def resolve_tz(name: str) -> ZoneInfo:
    """Resolve a timezone name, falling back to UTC (with a warning) if bad."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Unknown timezone %r — falling back to UTC.", name)
        return ZoneInfo("UTC")


def iso_date_in_tz(value: str | None, tz: ZoneInfo) -> date | None:
    """Calendar date of an ISO-8601 timestamp, as seen in `tz`.

    Naive timestamps are assumed to be UTC. Returns None for empty or
    unparseable values.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date()


# ---------------------------------------------------------------------------
# Voice session helpers
# ---------------------------------------------------------------------------


def session_seconds(started_at: str, ended_at: str | None, now: datetime) -> float:
    """Duration of a voice session in seconds.

    In-progress sessions (`ended_at` is None) are measured up to `now`.
    Clock-skew/bad data can never yield a negative duration.
    """
    start = datetime.fromisoformat(started_at)
    end = datetime.fromisoformat(ended_at) if ended_at else now
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return max(0.0, (end - start).total_seconds())


def voice_seconds_by_kind(rows: list) -> dict[str, float]:
    """Total seconds per session kind ('voice'/'stream') from `voice_sessions`
    rows. In-progress sessions count up to now; missing kinds are 0."""
    now = datetime.now(timezone.utc)
    totals: dict[str, float] = {}
    for row in rows:
        kind = row["kind"]
        totals[kind] = totals.get(kind, 0.0) + session_seconds(
            row["started_at"], row["ended_at"], now
        )
    return totals


# ---------------------------------------------------------------------------
# Leaderboard scheduling / rendering
# ---------------------------------------------------------------------------


def monthly_leaderboard_due(
    local: datetime, last_posted_month: str | None, post_hour: int
) -> bool:
    """True when the monthly leaderboard should post.

    Posts on the 1st of the month (local date), at/after `post_hour` local
    hours, and only if it hasn't already posted for that month —
    `last_posted_month` is the stored 'YYYY-MM' marker (None if never posted).
    Pure (no DB/clock) so the gate is directly testable.
    """
    if local.day != 1 or local.hour < post_hour:
        return False
    return last_posted_month != local.strftime("%Y-%m")


def leaderboard_lines(
    rows: list, names: list, self_id: int | str | None = None
) -> list[str]:
    """Render `xp` leaderboard rows as medal lines, e.g.
    `🥇 **Ada** — Level 3 (1234 XP)`.

    `names[i]` is the display name for `rows[i]`; None or an Exception (a
    failed fetch) falls back to `user <id>`. When `self_id` matches a row, it
    gets the ` ◀ you` marker (used by `!leaderboard`, not the monthly post).
    """
    lines = []
    for i, (row, name) in enumerate(zip(rows, names), start=1):
        if name is None or isinstance(name, Exception):
            name = f"user {row['user_id']}"
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"`{i}.`")
        you = (
            " ◀ you"
            if self_id is not None and str(row["user_id"]) == str(self_id)
            else ""
        )
        lines.append(f"{medal} **{name}** — Level {row['level']} ({row['xp']} XP){you}")
    return lines

# ---------------------------------------------------------------------------
# Year-in-review helpers (pure — no DB/network, so they are easy to test)
# ---------------------------------------------------------------------------


def year_window_utc(year: int, tz: ZoneInfo) -> tuple[str, str]:
    """UTC ISO bounds [start, end) of calendar year `year` as seen in `tz`.

    Both bounds use the same UTC ISO format the DB stores, so lexicographic
    comparison against stored timestamps is safe.
    """
    start = datetime(year, 1, 1, tzinfo=tz).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=tz).astimezone(timezone.utc)
    return start.isoformat(), end.isoformat()


def xp_deltas(baseline: list, end: list) -> dict[str, dict[str, int]]:
    """Per-user {messages, xp, level} deltas between two monthly_stats snapshots.

    `baseline`/`end` are rows (or dicts) with user_id/xp/messages/level keys.
    Users missing from `baseline` (they joined after it was taken) get deltas
    equal to their full `end` totals.
    """
    base = {str(r["user_id"]): r for r in baseline}
    out: dict[str, dict[str, int]] = {}
    for r in end:
        uid = str(r["user_id"])
        b = base.get(uid)
        out[uid] = {
            "messages": int(r["messages"]) - (int(b["messages"]) if b else 0),
            "xp": int(r["xp"]) - (int(b["xp"]) if b else 0),
            "level": int(r["level"]) - (int(b["level"]) if b else 0),
        }
    return out


def longest_day_streak(dates: Iterable[date]) -> int:
    """Longest run of consecutive calendar days in `dates` (plain consecutive —
    no grace day, unlike the all-time streak in update_streak). Empty -> 0."""
    days = sorted(set(dates))
    if not days:
        return 0
    best = run = 1
    for prev, cur in zip(days, days[1:]):
        run = run + 1 if (cur - prev).days == 1 else 1
        best = max(best, run)
    return best


def format_duration_hm(seconds: float) -> str:
    """Compact duration: '6h 12m', '45m', '2h'. Under a minute -> '0m'."""
    total = max(0, int(seconds))
    hours, mins = divmod(total // 60, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"
