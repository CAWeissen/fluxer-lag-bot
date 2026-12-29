"""Recurring background tasks (birthdays now; anniversaries/reminders later).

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

# How often the birthday loop evaluates due dates. Announcements are gated to
# BIRTHDAY_ANNOUNCE_HOUR (local time), so this only controls announcement
# latency (<= 15 min) and keeps restart catch-up prompt.
_BIRTHDAY_CHECK_INTERVAL = 15 * 60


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
        _BIRTHDAY_CHECK_INTERVAL,
        config.BIRTHDAY_ANNOUNCE_HOUR,
        config.GUILD_TIMEZONE,
    )
    while True:
        try:
            await _announce_due_birthdays(bot)
        except Exception:
            log.exception("Birthday announcement pass failed; retrying next cycle.")
        await asyncio.sleep(_BIRTHDAY_CHECK_INTERVAL)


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

        if not utils.birthday_matches_today(row["month"], row["day"], today):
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


class Scheduler:
    """Holds long-running background tasks tied to the bot's lifetime."""

    def __init__(self, bot: fluxer.Bot) -> None:
        self.bot = bot
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        self.add_task(birthday_announcement_loop(self.bot))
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