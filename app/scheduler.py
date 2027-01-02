"""Recurring background tasks (birthdays, anniversaries, leaderboard, events).

Tasks are coroutines registered with the Scheduler and tied to the bot's
lifetime. Each task must be defensive: wrap its body so one bad cycle can't
kill the loop.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import date, datetime, timezone
from typing import Any

import fluxer
from fluxer import Embed
from zoneinfo import ZoneInfo

from . import config, db, utils, wrapped

log = logging.getLogger(__name__)

# How often the announcement loops evaluate due dates. Announcements are gated
# to BIRTHDAY_ANNOUNCE_HOUR (local time), so this only controls announcement
# latency (<= 15 min) and keeps restart catch-up prompt.
_ANNOUNCE_CHECK_INTERVAL = 15 * 60

# Local hour (guild timezone) from which the monthly leaderboard posts: the
# first check pass on the 1st of the month at or after noon.
_MONTHLY_POST_HOUR = 12

# Local hour (guild timezone) from which scheduled event posts (server
# anniversary, year in review) go out: the first pass on the event day at or
# after noon, same cadence as the monthly leaderboard.
_EVENT_POST_HOUR = 12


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
        tz = utils.resolve_tz(row["timezone"] or config.GUILD_TIMEZONE)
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

    tz = utils.resolve_tz(config.GUILD_TIMEZONE)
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


async def monthly_leaderboard_loop(bot: fluxer.Bot) -> None:
    """Post the server leaderboard to its channel on the 1st of each month.

    Mirrors the birthday loop's cadence: every 15 minutes, the first pass on
    the 1st of the month (guild timezone) at/after noon posts the top 10 to
    the configured channel. The 'YYYY-MM' marker in guild_settings makes it
    fire exactly once per month; a failed post is retried on the next pass.
    """
    log.info(
        "Monthly leaderboard active (checks every %ds, posts 1st of month from %02d:00 %s).",
        _ANNOUNCE_CHECK_INTERVAL,
        _MONTHLY_POST_HOUR,
        config.GUILD_TIMEZONE,
    )
    while True:
        try:
            await _post_monthly_leaderboard(bot)
        except Exception:
            log.exception("Monthly leaderboard pass failed; retrying next cycle.")
        await asyncio.sleep(_ANNOUNCE_CHECK_INTERVAL)


async def _post_monthly_leaderboard(
    bot: fluxer.Bot, now_utc: datetime | None = None
) -> None:
    """One evaluation pass: post if due. `now_utc` is injectable for tests."""
    guilds = bot.guilds
    if not guilds:
        log.debug("Not in any guild yet — skipping monthly leaderboard pass.")
        return
    if len(guilds) > 1:
        log.warning(
            "Bot is in %d guilds; using the first (%s) for the monthly leaderboard.",
            len(guilds),
            guilds[0],
        )
    guild = guilds[0]

    settings = db.get_guild_settings(guild.id)
    channel_id = settings["leaderboard_channel_id"] if settings else None
    if not channel_id:
        return  # no channel configured yet

    tz = utils.resolve_tz(config.GUILD_TIMEZONE)
    now = now_utc or datetime.now(timezone.utc)
    local = now.astimezone(tz)
    if not utils.monthly_leaderboard_due(
        local, settings["last_leaderboard_post"], _MONTHLY_POST_HOUR
    ):
        return

    rows = db.get_leaderboard(guild.id, limit=10)
    if not rows:
        return  # nothing to post yet; don't mark — a later pass can still post

    # Resolve display names concurrently; failed fetches fall back to the id.
    async def _name(user_id: Any) -> str:
        try:
            user = await bot.fetch_user(str(user_id))
            return user.display_name
        except Exception:
            return f"user {user_id}"

    names = await asyncio.gather(*(_name(row["user_id"]) for row in rows))
    content = (
        f"### 🏆 LAG Leaderboard — {local.strftime('%B %Y')}\n"
        + "\n".join(utils.leaderboard_lines(rows, names))
    )

    try:
        channel = await bot.fetch_channel(channel_id)
        await channel.send(content=content)
    except Exception:
        # Don't mark: retry on the next pass (the post is a monthly milestone).
        log.exception("Failed to post monthly leaderboard in channel %s.", channel_id)
        return

    month_key = local.strftime("%Y-%m")
    db.set_guild_setting(guild.id, "last_leaderboard_post", month_key)
    log.info("Posted monthly leaderboard (%s) for guild %s.", month_key, guild.id)


async def monthly_snapshot_loop(bot: fluxer.Bot) -> None:
    """Snapshot cumulative XP totals at the start of each month.

    The xp table only stores cumulative totals, so per-year activity (the
    year in review) can't be reconstructed after the fact. On the first pass
    of each calendar month (guild timezone), every member's current totals
    are copied into `monthly_stats` for that 'YYYY-MM'. A year's deltas are
    then snapshot(Jan next year) - snapshot(Jan that year).

    Idempotent — re-running within a month just refreshes the values. If the
    bot is down on the 1st, the first pass after restart still snapshots
    (with a small catch-up skew, logged).
    """
    log.info(
        "Monthly snapshots active (checks every %ds, first pass of each month).",
        _ANNOUNCE_CHECK_INTERVAL,
    )
    while True:
        try:
            await _take_monthly_snapshot(bot)
        except Exception:
            log.exception("Monthly snapshot pass failed; retrying next cycle.")
        await asyncio.sleep(_ANNOUNCE_CHECK_INTERVAL)


async def _take_monthly_snapshot(
    bot: fluxer.Bot, now_utc: datetime | None = None
) -> None:
    """One evaluation pass: snapshot the current month if not done yet."""
    guilds = bot.guilds
    if not guilds:
        log.debug("Not in any guild yet — skipping snapshot pass.")
        return
    guild = guilds[0]

    now = now_utc or datetime.now(timezone.utc)
    local = now.astimezone(utils.resolve_tz(config.GUILD_TIMEZONE))
    month = local.strftime("%Y-%m")

    latest = db.get_latest_snapshot_month(guild.id)
    if latest is not None and latest >= month:
        return  # already snapshotted this month ('YYYY-MM' sorts lexically)

    count = db.snapshot_monthly_stats(guild.id, month)
    if count:
        log.info(
            "Snapshotted monthly XP stats for guild %s (%s, %d users).",
            guild.id,
            month,
            count,
        )


# ---------------------------------------------------------------------------
# Scheduled event posts (server anniversary, year in review)
# ---------------------------------------------------------------------------

_founded_warned = False


def _parse_founded_date() -> date | None:
    """SERVER_FOUNDED_AT (YYYY-MM-DD) as a date, or None if unset/invalid."""
    global _founded_warned
    raw = (config.SERVER_FOUNDED_AT or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        if not _founded_warned:
            log.warning(
                "SERVER_FOUNDED_AT %r is not a valid YYYY-MM-DD — anniversary disabled.",
                raw,
            )
            _founded_warned = True
        return None


async def event_loop(bot: fluxer.Bot) -> None:
    """Post scheduled events (server anniversary, year in review) and send
    the individual wrapped DMs when due.

    Every 15 minutes: on the anniversary date (SERVER_FOUNDED_AT) or on
    Jan 1, the first pass at/after _EVENT_POST_HOUR local time posts to the
    announcements channel configured via `!events channel`, and Jan 1 also
    DMs the wrapped review to every `!wrapped` opt-in. Channel events fire
    once per year (event_announcements dedupe); a failed post is retried on
    the next pass. Nothing channel-bound is marked while no channel is
    configured, so configuring it on the day still gets the post; wrapped DMs
    don't need a channel. EVENT_MESSAGES=0 disables the loop entirely
    (snapshots and birthdays are unaffected).
    """
    if not config.EVENT_MESSAGES:
        log.info("Event posts disabled (EVENT_MESSAGES=0).")
        return
    log.info(
        "Scheduled events active (checks every %ds, posts from %02d:00 %s).",
        _ANNOUNCE_CHECK_INTERVAL,
        _EVENT_POST_HOUR,
        config.GUILD_TIMEZONE,
    )
    while True:
        try:
            await _check_events(bot)
        except Exception:
            log.exception("Event pass failed; retrying next cycle.")
        await asyncio.sleep(_ANNOUNCE_CHECK_INTERVAL)


async def _check_events(bot: fluxer.Bot, now_utc: datetime | None = None) -> None:
    """One evaluation pass for all scheduled events."""
    guilds = bot.guilds
    if not guilds:
        log.debug("Not in any guild yet — skipping event pass.")
        return
    guild = guilds[0]

    now = now_utc or datetime.now(timezone.utc)
    local = now.astimezone(utils.resolve_tz(config.GUILD_TIMEZONE))
    if local.hour < _EVENT_POST_HOUR:
        return

    settings = db.get_guild_settings(guild.id)
    channel_id = settings["announcements_channel_id"] if settings else None
    # No announcements channel configured: nothing channel-bound can post yet
    # (check again on a later pass). Wrapped DMs don't need it — they run
    # regardless.

    if local.month == 1:
        if channel_id:
            await _post_year_in_review(bot, guild, channel_id, local)
        await wrapped.send_wrapped_dms(bot, guild, local)

    if not channel_id:
        return

    founded = _parse_founded_date()
    if founded is not None and utils.month_day_matches_today(
        founded.month, founded.day, local.date()
    ):
        await _post_server_anniversary(bot, guild, channel_id, founded, local)


async def _post_year_in_review(
    bot: fluxer.Bot, guild: Any, channel_id: str, local: datetime
) -> None:
    """Post the year in review for the year that just ended (runs Jan 1+)."""
    posting_year = local.year
    covered = posting_year - 1
    if db.event_announcement_done(guild.id, "year_review", posting_year):
        return

    tz = utils.resolve_tz(config.GUILD_TIMEZONE)
    start_iso, end_iso = utils.year_window_utc(covered, tz)

    # Baseline: the snapshot taken at the start of the covered year. If the
    # bot wasn't running then (e.g. 2026, the inception year), there is
    # nothing to diff against: skip permanently rather than retry all year.
    baseline = db.get_monthly_stats(guild.id, f"{covered}-01")
    if not baseline:
        log.info(
            "No %s baseline snapshot for guild %s — skipping the %d year in review.",
            f"{covered}-01",
            guild.id,
            covered,
        )
        db.mark_event_announced(guild.id, "year_review", posting_year)
        return

    # End state: the snapshot taken at the start of this month (the monthly
    # snapshot loop grabs it at midnight, which is the correct end-of-year
    # moment). Only take one here if it's missing — re-snapshotting at noon
    # would leak the new year's first hours into the recap.
    end_month = f"{posting_year}-01"
    if not db.get_monthly_stats(guild.id, end_month):
        db.snapshot_monthly_stats(guild.id, end_month)
    end = db.get_monthly_stats(guild.id, end_month)

    deltas = utils.xp_deltas(baseline, end)
    total_messages = sum(d["messages"] for d in deltas.values())
    total_xp = sum(d["xp"] for d in deltas.values())
    chat_top = sorted(deltas.items(), key=lambda kv: kv[1]["xp"], reverse=True)[:3]

    # Voice: 'voice' sessions started in the covered year. Stream sub-sessions
    # are excluded (that time is already in the parent voice session). In-
    # progress sessions are capped at the year boundary.
    end_dt = datetime.fromisoformat(end_iso)
    now_capped = min(local.astimezone(timezone.utc), end_dt)
    per_user_seconds: dict[str, float] = {}
    longest: tuple[float, str | None] = (0.0, None)
    for r in db.get_voice_sessions(guild.id, since=start_iso, until=end_iso):
        if r["kind"] != "voice":
            continue
        secs = utils.session_seconds(r["started_at"], r["ended_at"], now_capped)
        uid = str(r["user_id"])
        per_user_seconds[uid] = per_user_seconds.get(uid, 0.0) + secs
        if secs > longest[0]:
            longest = (secs, uid)
    voice_top = sorted(per_user_seconds.items(), key=lambda kv: kv[1], reverse=True)[:3]
    total_voice_seconds = sum(per_user_seconds.values())

    new_member_count = len(db.get_new_members_between(guild.id, start_iso, end_iso))
    achievements = db.count_achievements_between(guild.id, start_iso, end_iso)
    reactions = db.get_guild_year_reactions(guild.id, covered)
    total_reactions = sum(r["count"] for r in reactions)

    content = await _render_year_in_review(
        bot,
        guild,
        covered,
        total_messages=total_messages,
        total_xp=total_xp,
        chat_top=chat_top,
        total_voice_seconds=total_voice_seconds,
        voice_top=voice_top,
        longest=longest,
        new_member_count=new_member_count,
        achievements=achievements,
        total_reactions=total_reactions,
        top_reactions=reactions[:3],
    )

    try:
        channel = await bot.fetch_channel(channel_id)
        await channel.send(content=content)
    except Exception:
        # Don't mark: retry on the next pass (same as the monthly leaderboard).
        log.exception("Failed to post year in review in channel %s.", channel_id)
        return

    db.mark_event_announced(guild.id, "year_review", posting_year)
    log.info("Posted %d year in review for guild %s.", covered, guild.id)


async def _render_year_in_review(
    bot: fluxer.Bot,
    guild: Any,
    covered: int,
    *,
    total_messages: int,
    total_xp: int,
    chat_top: list[tuple[str, dict[str, int]]],
    total_voice_seconds: float,
    voice_top: list[tuple[str, float]],
    longest: tuple[float, str | None],
    new_member_count: int,
    achievements: int,
    total_reactions: int,
    top_reactions: list[Any],
) -> str:
    """Render the year-in-review post. Lines with no data are omitted."""

    async def _name(user_id: str) -> str:
        try:
            user = await bot.fetch_user(str(user_id))
            return user.display_name
        except Exception:
            return f"user {user_id}"

    server_name = guild.name or "LAG"
    medals = ("🥇", "🥈", "🥉")
    lines = [f"📊 **{server_name} — {covered} Year in Review**"]

    if total_voice_seconds:
        line = f"🎤 **{int(total_voice_seconds // 3600):,} hours** in voice together"
        if longest[1] is not None:
            who = await _name(longest[1])
            line += f" — longest call **{utils.format_duration_hm(longest[0])}** ({who})"
        lines.append(line)

    lines.append(f"💬 **{total_messages:,} messages** · **{total_xp:,} XP** earned")

    if new_member_count:
        lines.append(f"🌱 **{new_member_count:,} new members** joined — welcome home!")
    if achievements:
        lines.append(f"🏅 **{achievements:,} achievements** unlocked")
    if total_reactions:
        top = ", ".join(f"{r['emoji_display']} ×{r['count']:,}" for r in top_reactions)
        lines.append(f"😜 **{total_reactions:,} reactions** given — top: {top}")

    if voice_top:
        names = await asyncio.gather(*(_name(uid) for uid, _ in voice_top))
        parts = [
            f"{medals[i]} {name} **{utils.format_duration_hm(secs)}**"
            for i, ((_, secs), name) in enumerate(zip(voice_top, names))
        ]
        lines.append("🎤 Voice: " + " · ".join(parts))
    if chat_top:
        names = await asyncio.gather(*(_name(uid) for uid, _ in chat_top))
        parts = [
            f"{medals[i]} {name} **{stats['xp']:,} XP**"
            for i, ((_, stats), name) in enumerate(zip(chat_top, names))
        ]
        lines.append("💬 Chat: " + " · ".join(parts))

    return "\n".join(lines)


async def _post_server_anniversary(
    bot: fluxer.Bot, guild: Any, channel_id: str, founded: date, local: datetime
) -> None:
    """Post the server anniversary (runs on the founding month/day)."""
    posting_year = local.year
    years = posting_year - founded.year
    if years < 1:
        return  # not a full year since founding yet
    if db.event_announcement_done(guild.id, "anniversary", posting_year):
        return

    tz = utils.resolve_tz(config.GUILD_TIMEZONE)
    founding_iso = datetime(
        founded.year, founded.month, founded.day, tzinfo=tz
    ).astimezone(timezone.utc).isoformat()
    now_dt = local.astimezone(timezone.utc)

    voice_seconds = sum(
        utils.session_seconds(r["started_at"], r["ended_at"], now_dt)
        for r in db.get_voice_sessions(guild.id, since=founding_iso)
        if r["kind"] == "voice"
    )
    total_messages = db.total_messages(guild.id)
    member_count = getattr(guild, "member_count", None) or db.count_members(guild.id)

    year_word = "year" if years == 1 else "years"
    content = (
        f"🎉 **{guild.name or 'LAG'}** is **{years} {year_word}** old today!\n"
        f"👥 **{member_count:,} members** · 💬 **{total_messages:,} messages** · "
        f"🎤 **{int(voice_seconds // 3600):,} hours** in voice since founding"
    )

    try:
        channel = await bot.fetch_channel(channel_id)
        await channel.send(content=content)
    except Exception:
        # Don't mark: retry on the next pass (same as the monthly leaderboard).
        log.exception("Failed to post server anniversary in channel %s.", channel_id)
        return

    db.mark_event_announced(guild.id, "anniversary", posting_year)
    log.info("Posted server anniversary (%d years) for guild %s.", years, guild.id)


class Scheduler:
    """Holds long-running background tasks tied to the bot's lifetime."""

    def __init__(self, bot: fluxer.Bot) -> None:
        self.bot = bot
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        self.add_task(birthday_announcement_loop(self.bot))
        self.add_task(anniversary_loop(self.bot))
        self.add_task(monthly_leaderboard_loop(self.bot))
        # Snapshot before events: the year in review diffs monthly snapshots.
        self.add_task(monthly_snapshot_loop(self.bot))
        self.add_task(event_loop(self.bot))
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