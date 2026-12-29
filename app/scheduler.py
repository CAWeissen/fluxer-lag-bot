"""Recurring background tasks (birthdays + join anniversaries).

Tasks are coroutines registered with the Scheduler and tied to the bot's
lifetime. Each task must be defensive: wrap its body so one bad cycle can't
kill the loop.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import date, datetime, timezone
from functools import lru_cache
from typing import Any

import fluxer
from fluxer import Embed
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, db, utils

log = logging.getLogger(__name__)

# How often the announcement loops evaluate due dates. Announcements are gated
# to BIRTHDAY_ANNOUNCE_HOUR (local time), so this only controls announcement
# latency (<= 15 min) and keeps restart catch-up prompt.
_ANNOUNCE_CHECK_INTERVAL = 15 * 60


@lru_cache(maxsize=None)
def _resolve_tz(name: str) -> ZoneInfo:
    """Resolve a timezone name, falling back to UTC (with a warning) if bad."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Unknown timezone %r — falling back to UTC.", name)
        return ZoneInfo("UTC")


async def birthday_announcement_loop(bot: fluxer.Bot) -> None:
    """Announce birthdays that are due, once per person per year.

    Every 15 minutes, each stored birthday is evaluated in its effective
    timezone (personal override, else the guild timezone). A birthday is
    announced on the first pass where the local date matches (Feb 29 rolls to
    Feb 28 in non-leap years), the local hour has reached
    BIRTHDAY_ANNOUNCE_HOUR, and it hasn't been announced this year yet.
    """
    log.info(
        "Birthday announcements active (checks every %ds, from %02d:00 %s).",
        _ANNOUNCE_CHECK_INTERVAL,
        config.BIRTHDAY_ANNOUNCE_HOUR,
        config.GUILD_TIMEZONE,
    )
    while True:
        try:
            await _announce_due_birthdays(bot)
        except Exception:
            log.exception("Birthday announcement pass failed; retrying next cycle.")
        await asyncio.sleep(_ANNOUNCE_CHECK_INTERVAL)


async def _announce_due_birthdays(bot: fluxer.Bot) -> None:
    rows = db.get_all_birthdays()
    if not rows:
        return

    # Birthdays are global but the announcement channel is per-guild. This bot
    # serves a single guild (see GUILD_TIMEZONE), so use its settings.
    guilds = bot.guilds
    if not guilds:
        log.debug("Not in any guild yet — skipping birthday pass.")
        return
    if len(guilds) > 1:
        log.warning(
            "Bot is in %d guilds; using the first (%s) for birthday announcements.",
            len(guilds),
            guilds[0],
        )
    settings = db.get_guild_settings(guilds[0].id)
    channel_id = settings["birthday_channel_id"] if settings else None

    now_utc = datetime.now(timezone.utc)
    for row in rows:
        tz = _resolve_tz(row["timezone"] or config.GUILD_TIMEZONE)
        local = now_utc.astimezone(tz)
        today = local.date()

        if not utils.month_day_matches_today(row["month"], row["day"], today):
            continue
        if row["last_announced_year"] == today.year:
            continue
        if local.hour < config.BIRTHDAY_ANNOUNCE_HOUR:
            continue

        log.info("Birthday due: user %s (%02d-%02d).", row["user_id"], row["month"], row["day"])
        await _announce_one(bot, row, channel_id, today)
        # Mark regardless of delivery success: a broken channel/DM should log,
        # not spam a retry every 15 minutes for the rest of the day.
        db.mark_birthday_announced(row["user_id"], today.year)


async def _announce_one(
    bot: fluxer.Bot, row: Any, channel_id: str | None, today: date
) -> None:
    try:
        user = await bot.fetch_user(str(row["user_id"]))
    except Exception:
        log.warning("Could not fetch user %s for birthday announcement.", row["user_id"])
        return

    age = utils.age_as_of(row["year"], row["month"], row["day"], today)
    age_line = f" Turning **{age}** today! 🎂" if age is not None else ""

    # Channel announcement (if configured).
    if channel_id:
        try:
            channel = await bot.fetch_channel(channel_id)
            embed = Embed(
                title="🎉 Happy Birthday!",
                description=f"{user.mention} — today is **{user.display_name}**'s birthday!{age_line}",
                color=0xE91E63,
            )
            await channel.send(embed=embed)
        except Exception:
            log.exception("Failed to post birthday announcement in channel %s.", channel_id)

    # Personal DM (best effort — DMs may be closed).
    try:
        dm = Embed(
            title="🎉 Happy Birthday!",
            description=f"Happy birthday, **{user.display_name}**! 🎂{age_line}",
            color=0xE91E63,
        )
        await user.send(embed=dm)
    except Exception:
        log.warning("Could not DM %s about their birthday (DMs closed?).", user.display_name)


def _join_date_in_tz(value: str | None, tz: ZoneInfo) -> date | None:
    """Calendar date of a joined_at timestamp, as seen in `tz`."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date()


async def anniversary_loop(bot: fluxer.Bot) -> None:
    """DM join anniversaries that are due, once per member per year.

    Mirrors the birthday loop: every 15 minutes, members whose join date
    falls on today (guild timezone, Feb 29 rolls to Feb 28 in non-leap years)
    get a DM on the first pass at/after BIRTHDAY_ANNOUNCE_HOUR, unless one was
    already sent this year. First anniversaries start at one full year.
    """
    log.info(
        "Anniversary announcements active (checks every %ds, from %02d:00 %s).",
        _ANNOUNCE_CHECK_INTERVAL,
        config.BIRTHDAY_ANNOUNCE_HOUR,
        config.GUILD_TIMEZONE,
    )
    while True:
        try:
            await _announce_due_anniversaries(bot)
        except Exception:
            log.exception("Anniversary announcement pass failed; retrying next cycle.")
        await asyncio.sleep(_ANNOUNCE_CHECK_INTERVAL)


async def _announce_due_anniversaries(bot: fluxer.Bot) -> None:
    guilds = bot.guilds
    if not guilds:
        log.debug("Not in any guild yet — skipping anniversary pass.")
        return
    # Join dates are per-guild; this bot serves a single guild (see the
    # birthday loop for the same assumption).
    guild = guilds[0]

    rows = db.get_members_with_joined_at(guild.id)
    if not rows:
        return

    tz = _resolve_tz(config.GUILD_TIMEZONE)
    local = datetime.now(timezone.utc).astimezone(tz)
    today = local.date()
    if local.hour < config.BIRTHDAY_ANNOUNCE_HOUR:
        return

    server_name = guild.name or "LAG"
    for row in rows:
        joined = _join_date_in_tz(row["joined_at"], tz)
        if joined is None:
            continue
        if not utils.month_day_matches_today(joined.month, joined.day, today):
            continue
        years = utils.anniversary_years(joined, today)
        if years is None:
            continue  # less than a year — nothing to celebrate yet
        if row["last_anniversary_year"] == today.year:
            continue

        log.info(
            "Anniversary due: user %s in guild %s (%d year(s)).",
            row["user_id"],
            guild.id,
            years,
        )
        await _announce_anniversary(bot, row, years, server_name)
        # Mark regardless of delivery success (same rationale as birthdays):
        # a closed DM should log, not retry every 15 minutes all day.
        db.mark_anniversary_announced(guild.id, row["user_id"], today.year)


async def _announce_anniversary(
    bot: fluxer.Bot, row: Any, years: int, server_name: str
) -> None:
    try:
        user = await bot.fetch_user(str(row["user_id"]))
    except Exception:
        log.warning("Could not fetch user %s for anniversary announcement.", row["user_id"])
        return

    year_word = "year" if years == 1 else "years"
    embed = Embed(
        title="🎉 Join Anniversary!",
        description=(
            f"Happy anniversary, {user.mention}! You've been in **{server_name}** "
            f"for **{years} {year_word}** — thanks for being part of the crew! 🎉"
        ),
        color=0xF1C40F,
    )
    try:
        await user.send(embed=embed)
    except Exception:
        log.warning(
            "Could not DM %s about their anniversary (DMs closed?).",
            user.display_name,
        )


class Scheduler:
    """Holds long-running background tasks tied to the bot's lifetime."""

    def __init__(self, bot: fluxer.Bot) -> None:
        self.bot = bot
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        self.add_task(birthday_announcement_loop(self.bot))
        self.add_task(anniversary_loop(self.bot))
        log.info("Scheduler started.")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def add_task(self, coro: Coroutine[Any, Any, None]) -> None:
        """Schedule a coroutine as a managed background task."""
        self._tasks.append(asyncio.create_task(coro))