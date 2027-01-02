"""Individual year-in-review ("wrapped") DMs.

On Jan 1 (after the server post) every member who ran `!wrapped` gets a
personal recap DM of the year that just ended: chat/XP/level, most-active
channel, voice + streaming hours, longest call, longest streak, achievements,
reactions given + top emojis, and their most-reacted message.

Delivery is per-user and resumable: `wrapped_sent` marks each member once
handled, so a failed pass only retries the members it didn't reach. DM-closed
(Forbidden) members are marked too (no year-long retry); anything else
retries on the next pass. fluxer.py's HTTP layer handles 429s, and sends are
still paced politely.

Data notes: message_log / reaction_givens / message_reactions start at
deploy — nothing is backfilled. Chat deltas come from the monthly snapshots
(same as the server post). Streaks here are plain consecutive days (the
all-time !rank streak has a 1-day grace), so the two can differ.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

import fluxer
from fluxer.errors import Forbidden

from . import achievements, config, db, utils

log = logging.getLogger(__name__)

# Courtesy pacing between DMs, on top of fluxer.py's per-route 429 handling.
_DM_PACING_SECONDS = 1.0


def build_wrapped_stats(
    guild_id: int | str,
    user_id: int | str,
    covered: int,
    tz: Any,
    *,
    delta: dict[str, int],
    level_end: int | None,
) -> dict[str, Any]:
    """Gather everything one member's wrapped review shows (DB queries only —
    no HTTP). `delta` is the user's {messages, xp, level} entry from
    xp_deltas(); `level_end` is their level at year's end (None if unknown)."""
    start_iso, end_iso = utils.year_window_utc(covered, tz)
    end_dt = datetime.fromisoformat(end_iso)

    # Voice + streaming: sessions started in the covered year. Stream
    # sub-sessions are counted separately — their time is already inside the
    # parent voice session, same treatment as the server post.
    voice_seconds = 0.0
    stream_seconds = 0.0
    longest_seconds = 0.0
    longest_started: str | None = None
    for r in db.get_voice_sessions(
        guild_id, user_id=user_id, since=start_iso, until=end_iso
    ):
        secs = utils.session_seconds(r["started_at"], r["ended_at"], end_dt)
        if r["kind"] == "voice":
            voice_seconds += secs
            if secs > longest_seconds:
                longest_seconds, longest_started = secs, r["started_at"]
        elif r["kind"] == "stream":
            stream_seconds += secs

    # Longest run of consecutive active days (guild-tz calendar), from the
    # message log. Plain consecutive — see the module docstring.
    days = {
        datetime.fromisoformat(ts).astimezone(tz).date()
        for ts in db.get_user_message_times(guild_id, user_id, start_iso, end_iso)
    }
    streak = utils.longest_day_streak(days)

    unlocked = [
        achievements.ACHIEVEMENTS_BY_ID[r["achievement_id"]].name
        for r in db.get_achievements_between(
            guild_id, start_iso, end_iso, user_id=user_id
        )
        if r["achievement_id"] in achievements.ACHIEVEMENTS_BY_ID
    ]

    reactions = db.get_user_year_reactions(guild_id, user_id, covered)

    return {
        "messages": delta.get("messages", 0),
        "xp": delta.get("xp", 0),
        "level_delta": delta.get("level", 0),
        "level_end": level_end,
        "top_channel": db.get_top_channel(guild_id, user_id, start_iso, end_iso),
        "voice_seconds": voice_seconds,
        "stream_seconds": stream_seconds,
        "longest_call_seconds": longest_seconds,
        "longest_call_started": longest_started,
        "streak": streak,
        "achievements": unlocked,
        "reactions_total": sum(r["count"] for r in reactions),
        "top_reactions": reactions[:3],
        "top_message": db.get_user_top_message(guild_id, user_id, start_iso, end_iso),
    }


def render_wrapped_review(covered: int, stats: dict[str, Any], tz: Any) -> str:
    """Render one member's wrapped review. Lines with no data are omitted."""
    lines = [f"🎉 **Your {covered} in Review**"]

    chat = f"💬 **{stats['messages']:,} messages** · **{stats['xp']:,} XP** earned"
    if stats["level_delta"] > 0 and stats["level_end"] is not None:
        chat += f" · Level {stats['level_end'] - stats['level_delta']} → {stats['level_end']}"
    lines.append(chat)

    if stats["top_channel"]:
        channel_id, count = stats["top_channel"]
        lines.append(f"📺 Most active in <#{channel_id}> — {count:,} messages")

    if stats["voice_seconds"] or stats["stream_seconds"]:
        line = f"🎤 **{utils.format_duration_hm(stats['voice_seconds'])}** in voice"
        if stats["stream_seconds"]:
            line += f" · 🎥 **{utils.format_duration_hm(stats['stream_seconds'])}** streaming"
        lines.append(line)

    if stats["longest_call_started"]:
        when = datetime.fromisoformat(stats["longest_call_started"]).astimezone(tz)
        lines.append(
            f"📞 Longest call: **{utils.format_duration_hm(stats['longest_call_seconds'])}**"
            f" ({when.strftime('%b')} {when.day})"
        )

    if stats["streak"]:
        lines.append(f"🔥 Longest streak: **{stats['streak']} days**")

    unlocked = stats["achievements"]
    if unlocked:
        line = f"🏅 **{len(unlocked)} achievements** unlocked"
        if len(unlocked) <= 3:
            line += " — " + ", ".join(unlocked)
        else:
            line += " — " + ", ".join(unlocked[:2]) + "…"
        lines.append(line)

    if stats["reactions_total"]:
        top = ", ".join(
            f"{r['emoji_display']} ×{r['count']:,}" for r in stats["top_reactions"]
        )
        lines.append(f"😜 **{stats['reactions_total']:,} reactions** given — top: {top}")

    if stats["top_message"]:
        content, count = stats["top_message"]
        quote = " ".join(content.split())  # collapse newlines/whitespace
        if len(quote) > 120:
            quote = quote[:117] + "…"
        lines.append(f"🌟 Top message ({count:,} reactions): \"{quote}\"")

    lines.append("")
    lines.append("_You're getting this because you opted in — `!wrapped` to turn it off._")
    return "\n".join(lines)


async def _current_member_ids(guild: Any) -> set[str]:
    """Ids of the guild's current members (paginated), so ex-members are
    never DM'd."""
    ids: set[str] = set()
    after: int | None = None
    while True:
        batch = await guild.fetch_members(limit=1000, after=after)
        ids.update(str(m.user.id) for m in batch)
        if len(batch) < 1000:
            break
        after = int(batch[-1].user.id)
    return ids


async def send_wrapped_dms(bot: fluxer.Bot, guild: Any, local: datetime) -> int:
    """DM the wrapped review for the year that just ended to every opted-in
    current member. Returns the number of members handled (delivered or
    permanently skipped); unhandled members retry on the next pass."""
    covered = local.year - 1
    pending = [
        uid
        for uid in db.get_wrapped_optins(guild.id)
        if not db.wrapped_dm_sent(guild.id, uid, covered)
    ]
    if not pending:
        return 0

    tz = utils.resolve_tz(config.GUILD_TIMEZONE)
    try:
        member_ids = await _current_member_ids(guild)
    except Exception:
        log.exception("Could not fetch members for guild %s; wrapped DMs wait.", guild.id)
        return 0

    # End-of-year snapshot: the monthly snapshot loop takes it at midnight;
    # fall back to taking one now if it's missing (same as the server post).
    end_month = f"{local.year}-01"
    end_rows = db.get_monthly_stats(guild.id, end_month)
    if not end_rows:
        log.info(
            "No %s snapshot for guild %s — taking one for the wrapped DMs.",
            end_month,
            guild.id,
        )
        db.snapshot_monthly_stats(guild.id, end_month)
        end_rows = db.get_monthly_stats(guild.id, end_month)
    baseline = db.get_monthly_stats(guild.id, f"{covered}-01")
    deltas = utils.xp_deltas(baseline, end_rows)
    level_end = {str(r["user_id"]): r["level"] for r in end_rows}

    handled = 0
    for user_id in pending:
        if user_id not in member_ids:
            continue  # left the server — nothing to deliver
        stats = build_wrapped_stats(
            guild.id,
            user_id,
            covered,
            tz,
            delta=deltas.get(user_id, {}),
            level_end=level_end.get(user_id),
        )
        content = render_wrapped_review(covered, stats, tz)
        try:
            user = await bot.fetch_user(user_id)
            await user.send(content=content)
        except Forbidden:
            # DMs closed: mark anyway so we don't retry all year.
            db.mark_wrapped_sent(guild.id, user_id, covered)
            handled += 1
            log.warning(
                "Could not DM a wrapped review to %s (DMs closed?).", user_id
            )
        except Exception:
            # Transient: don't mark, retry on the next pass.
            log.exception(
                "Failed to DM wrapped review to %s; retrying next pass.", user_id
            )
            continue
        else:
            db.mark_wrapped_sent(guild.id, user_id, covered)
            handled += 1
        await asyncio.sleep(_DM_PACING_SECONDS)

    log.info("Wrapped DMs for %d: %d handled.", covered, handled)
    return handled