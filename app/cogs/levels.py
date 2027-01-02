"""Leveling — XP for chatting and voice time, streaks, achievements,
`!rank`/`!leaderboard`.

Every non-bot, non-command message in a server counts toward the sender's
message total; XP is additionally awarded at most once per
`config.XP_COOLDOWN_SECONDS`. Voice time earns XP too (`config.
VOICE_XP_PER_MINUTE` per full minute), awarded by `evaluate_voice_achievements`
when a voice session ends, so voice-only members keep pace with chatters.
Level curve: `level = floor(sqrt(xp / 50))` (see utils.xp_for_level). The
message handler also updates the daily activity streak (utils.update_streak)
and checks the achievement registry (app.achievements), awarding XP and DMing
each unlock. Level-ups and achievement unlocks are announced via DM (logged,
not retried, if DMs are closed) — rewards are bragging rights only, no perks.

The `xp` table is keyed by (user_id, guild_id), so each server tracks its
own leaderboard. The DB layer is synchronous, so the read-compute-write in
`on_message` has no await points and cannot interleave with itself.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timezone

import fluxer
from fluxer import Cog, Embed
from fluxer.checks import has_permission
from fluxer.enums import Permissions

from .. import achievements, config, db, utils

log = logging.getLogger(__name__)

# <@123>, <@!123>, or a bare snowflake.
_USER_MENTION_RE = re.compile(r"<@!?(\d{15,})>")
# <#123> channel mention.
_CHANNEL_MENTION_RE = re.compile(r"<#(\d{15,})>")

_LEVELUP_COLOR = 0x5865F2
_ACHIEVEMENT_COLOR = 0xF1C40F


def _parse_target_id(args: str, fallback: int | str) -> int | str:
    """Pick a user from `args` (mention or bare id), else `fallback`."""
    match = _USER_MENTION_RE.search(args)
    if match:
        return match.group(1)
    for token in args.split():
        if token.isdigit():
            return token
    return fallback


def _progress_bar(fraction: float, width: int = 10) -> str:
    """Render a text progress bar like ▰▰▰▱▱▱▱▱▱▱ for 0.0..1.0."""
    fraction = min(1.0, max(0.0, fraction))
    filled = round(fraction * width)
    return "▰" * filled + "▱" * (width - filled)


class LevelsCog(Cog):
    """Message tracking, XP, levels, rank and leaderboard."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    # -- XP tracking ---------------------------------------------------------

    @Cog.listener()
    async def on_message(self, message: fluxer.Message) -> None:
        """Count eligible messages, award XP, update the streak, check achievements."""
        if message.author.bot:
            return
        guild_id = self._guild_id_of(message)
        if guild_id is None:
            return  # DMs don't earn XP
        if message.content.startswith(config.PREFIX):
            return  # commands don't earn XP

        # Log the message for the individual wrapped reviews (most-active
        # channel, per-year streak days, top message). The snowflake-derived
        # timestamp is normalized to the same UTC ISO format the DB uses.
        db.log_message(
            message.id,
            guild_id,
            message.author.id,
            message.channel_id,
            message.created_at.astimezone(timezone.utc).isoformat(),
            message.content,
        )

        now = datetime.now(timezone.utc)
        local = now.astimezone(utils.resolve_tz(config.GUILD_TIMEZONE))
        today = local.date()

        row = db.get_xp(message.author.id, guild_id)
        old_xp = row["xp"] if row else 0
        old_level = row["level"] if row else 0
        messages = (row["messages"] if row else 0) + 1
        night_owl = row["night_owl_messages"] if row else 0
        early_bird = row["early_bird_messages"] if row else 0

        # Cumulative time-of-day counters (guild tz, half-open windows:
        # Night Owl 00:00-04:00, Early Bird 04:00-07:00).
        if local.hour < 4:
            night_owl += 1
        elif local.hour < 7:
            early_bird += 1

        # XP gain (cooldown-gated).
        last_at = row["last_xp_gain_at"] if row else None
        granted = utils.cooldown_elapsed(last_at, now, config.XP_COOLDOWN_SECONDS)
        gain = utils.roll_xp_gain() if granted else 0
        xp_after_message = old_xp + gain
        last_at = now.isoformat() if granted else last_at

        # Daily streak (guild-tz calendar).
        streak_row = db.get_streak(message.author.id, guild_id)
        last_active = (
            date.fromisoformat(streak_row["last_active_date"])
            if streak_row and streak_row["last_active_date"]
            else None
        )
        new_current, new_longest, streak_changed = utils.update_streak(
            streak_row["current_streak"] if streak_row else 0,
            streak_row["longest_streak"] if streak_row else 0,
            last_active,
            today,
        )
        if streak_changed:
            db.record_streak(
                message.author.id,
                guild_id,
                current_streak=new_current,
                longest_streak=new_longest,
                last_active_date=today.isoformat(),
            )

        # Cumulative voice/stream time (open sessions count up to now).
        voice_totals = utils.voice_seconds_by_kind(
            db.get_voice_sessions(guild_id, user_id=message.author.id)
        )

        # Achievements: resolve unlocks (with cascades), then persist the final
        # XP/level in a single write so award XP and message XP are never split.
        state = achievements.AchievementState(
            level=utils.level_for_xp(xp_after_message),
            messages=messages,
            current_streak=new_current,
            night_owl_messages=night_owl,
            early_bird_messages=early_bird,
            days_since_last_message=(today - last_active).days if last_active else None,
            years_since_join=self._tenure_years(message.author.id, guild_id, today),
            voice_seconds=voice_totals.get("voice", 0.0),
            stream_seconds=voice_totals.get("stream", 0.0),
            earned=db.get_earned_achievements(message.author.id, guild_id),
        )
        unlocks, final_xp = achievements.resolve_unlocks(state, xp_after_message)
        final_level = state.level

        db.record_xp_message(
            message.author.id,
            guild_id,
            xp=final_xp,
            level=final_level,
            messages=messages,
            last_xp_gain_at=last_at,
            night_owl_messages=night_owl,
            early_bird_messages=early_bird,
        )

        earned_at = now.isoformat()
        for unlock in unlocks:
            db.record_achievement(
                message.author.id, guild_id, unlock.achievement.id, earned_at
            )
            await self._announce_achievement(message.author, unlock)

        if final_level > old_level:
            await self._announce_level_up(message.author, final_level, final_xp)

    def _tenure_years(
        self, user_id: int | str, guild_id: int | str, today: date
    ) -> int | None:
        """Whole years of membership as of `today`, or None if the join date
        is unknown. Used for the OG achievement (>= 1 year)."""
        member = db.get_member(guild_id, user_id)
        if not member or not member["joined_at"]:
            return None
        joined = utils.iso_date_in_tz(member["joined_at"], utils.resolve_tz(config.GUILD_TIMEZONE))
        if joined is None:
            return None
        return (today - joined).days // 365

    async def evaluate_voice_achievements(
        self, user_id: int | str, guild_id: int | str, *, voice_xp: int = 0
    ) -> None:
        """Award voice XP and check achievements after a voice session ends.

        Called by the voice cog when a session closes (disconnect, move, or
        stream toggle) and at startup for sessions orphaned by a restart.
        `voice_xp` is the XP for the voice session that just ended — 0 for
        stream-only closes, since streaming time is a subset of voice time.

        Everything except the voice totals is unchanged since the user's last
        message, so the state snapshot is built straight from the DB and run
        through the same resolve/award/announce pipeline as on_message.
        """
        now = datetime.now(timezone.utc)
        local = now.astimezone(utils.resolve_tz(config.GUILD_TIMEZONE))
        today = local.date()

        row = db.get_xp(user_id, guild_id)
        old_xp = row["xp"] if row else 0
        old_level = row["level"] if row else 0
        xp_base = old_xp + voice_xp  # voice XP joins the same pool as message XP
        messages = row["messages"] if row else 0
        night_owl = row["night_owl_messages"] if row else 0
        early_bird = row["early_bird_messages"] if row else 0

        streak_row = db.get_streak(user_id, guild_id)
        last_active = (
            date.fromisoformat(streak_row["last_active_date"])
            if streak_row and streak_row["last_active_date"]
            else None
        )

        voice_totals = utils.voice_seconds_by_kind(
            db.get_voice_sessions(guild_id, user_id=user_id)
        )

        state = achievements.AchievementState(
            level=utils.level_for_xp(xp_base),
            messages=messages,
            current_streak=streak_row["current_streak"] if streak_row else 0,
            night_owl_messages=night_owl,
            early_bird_messages=early_bird,
            days_since_last_message=(today - last_active).days if last_active else None,
            years_since_join=self._tenure_years(user_id, guild_id, today),
            voice_seconds=voice_totals.get("voice", 0.0),
            stream_seconds=voice_totals.get("stream", 0.0),
            earned=db.get_earned_achievements(user_id, guild_id),
        )
        unlocks, final_xp = achievements.resolve_unlocks(state, xp_base)
        if not unlocks and voice_xp <= 0:
            return  # Nothing changed for this user.

        # Persist the new total (voice XP + achievement awards). Message
        # count, streak, time-of-day counters, and the message-XP cooldown
        # are unchanged — voice time doesn't touch them.
        db.record_xp_message(
            user_id,
            guild_id,
            xp=final_xp,
            level=state.level,
            messages=messages,
            last_xp_gain_at=row["last_xp_gain_at"] if row else None,
            night_owl_messages=night_owl,
            early_bird_messages=early_bird,
        )

        earned_at = now.isoformat()
        for unlock in unlocks:
            db.record_achievement(user_id, guild_id, unlock.achievement.id, earned_at)

        # Announcements are best-effort: DMs need a User object and the voice
        # event only carries ids. A failed fetch loses the DMs, never the XP.
        if not unlocks and state.level <= old_level:
            return
        try:
            user = await self.bot.fetch_user(str(user_id))
        except Exception:
            user = None
            log.warning("Could not fetch user %s for voice reward DMs.", user_id)
        if user is None:
            return

        for unlock in unlocks:
            await self._announce_achievement(user, unlock)
        if state.level > old_level:
            await self._announce_level_up(user, state.level, final_xp)

    @staticmethod
    def _guild_id_of(message: fluxer.Message) -> int | None:
        """Guild id for a message, falling back to the cached channel.

        fluxer.py attaches the guild object only when it is cached; the
        channel cache usually knows the guild id even if that lookup missed.
        """
        if message.guild_id is not None:
            return message.guild_id
        channel = message.channel
        return channel.guild_id if channel else None

    async def _announce_level_up(self, user: fluxer.User, level: int, xp: int) -> None:
        """DM a level-up notice; log (don't retry) if DMs are closed."""
        embed = Embed(
            title=f"🎉 Level {level}!",
            description=(
                f"{user.mention} reached **level {level}** — {xp} XP total. "
                "Keep chatting to climb higher!"
            ),
            color=_LEVELUP_COLOR,
        )
        try:
            await user.send(embed=embed)
        except Exception:
            log.warning(
                "Could not DM %s about reaching level %s (DMs closed?).",
                user.display_name,
                level,
            )

    async def _announce_achievement(
        self, user: fluxer.User, unlock: achievements.Unlock
    ) -> None:
        """DM an achievement unlock; log (don't retry) if DMs are closed."""
        achievement = unlock.achievement
        embed = Embed(
            title=f"{achievement.emoji} Achievement unlocked: {achievement.name}!",
            description=(
                f"{user.mention} — {achievement.description} "
                f"**+{unlock.xp} XP**"
            ),
            color=_ACHIEVEMENT_COLOR,
        )
        try:
            await user.send(embed=embed)
        except Exception:
            log.warning(
                "Could not DM %s about the %s achievement (DMs closed?).",
                user.display_name,
                achievement.name,
            )

    # -- commands ------------------------------------------------------------

    @Cog.command()
    async def rank(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Show XP/level progress. Usage: !rank [@user]"""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return

        target_id = _parse_target_id(args, ctx.author.id)
        is_self = str(target_id) == str(ctx.author.id)
        row = db.get_xp(target_id, ctx.guild_id)

        if row is None:
            name = ctx.author.display_name if is_self else await self._display_name(target_id)
            await ctx.reply(
                f"📊 **{name}** has no XP yet — just chat in the server to start earning!"
            )
            return

        level, into_level, next_level_at = utils.xp_progress(row["xp"])
        base = utils.xp_for_level(level)
        span = next_level_at - base
        bar = _progress_bar(into_level / span if span else 0.0)
        position = db.get_xp_rank(target_id, ctx.guild_id)

        name = ctx.author.display_name if is_self else await self._display_name(target_id)
        rank_line = f", rank **#{position}**" if position else ""
        streak = db.get_streak(target_id, ctx.guild_id)
        streak_line = ""
        if streak and streak["current_streak"]:
            streak_line = (
                f"\n🔥 **{streak['current_streak']}-day streak** "
                f"(best: {streak['longest_streak']})"
            )
        await ctx.reply(
            f"📊 **{name}** — Level **{level}**{rank_line}\n"
            f"{bar} {row['xp'] - base}/{span} XP into level {level + 1} "
            f"({row['xp']} XP total)\n"
            f"💬 {row['messages']} messages counted{streak_line}"
        )

    @Cog.command()
    async def achievements(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Show earned achievements. Usage: !achievements [@user]"""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return

        target_id = _parse_target_id(args, ctx.author.id)
        is_self = str(target_id) == str(ctx.author.id)
        name = ctx.author.display_name if is_self else await self._display_name(target_id)

        earned = db.get_earned_achievements(target_id, ctx.guild_id)
        unlocked = [a for a in achievements.ACHIEVEMENTS if a.id in earned]
        if not unlocked:
            await ctx.reply(
                f"🏅 **{name}** hasn't unlocked any achievements yet — "
                "keep chatting to earn some!"
            )
            return

        lines = [f"{a.emoji} **{a.name}** — {a.description}" for a in unlocked]
        await ctx.reply(
            f"🏅 **{name}** — {len(unlocked)}/{len(achievements.ACHIEVEMENTS)} achievements\n"
            + "\n".join(lines)
        )

    @Cog.command()
    async def leaderboard(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Show the top 10, or set the monthly post channel.

        Usage: !leaderboard | !leaderboard channel <#channel|id>
        """
        parts = args.split()
        if parts and parts[0].lower() == "channel":
            # Admin-only: wrap the impl in the library's permission check
            # (same pattern as !birthday channel).
            guard = has_permission(Permissions.MANAGE_GUILD)(self._set_channel)
            await guard(ctx, *parts[1:])
            return

        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return

        rows = db.get_leaderboard(ctx.guild_id, limit=10)
        if not rows:
            await ctx.reply("🏆 No XP recorded yet — someone say something in chat!")
            return

        # Resolve display names concurrently; fall back to the raw id.
        names = await asyncio.gather(
            *(self._display_name(row["user_id"]) for row in rows),
            return_exceptions=True,
        )
        lines = utils.leaderboard_lines(rows, names, self_id=ctx.author.id)
        await ctx.reply("### 🏆 LAG Leaderboard\n" + "\n".join(lines))

    async def _set_channel(self, ctx: fluxer.Message, *rest: str) -> None:
        """Configure the monthly leaderboard channel (MANAGE_GUILD-gated)."""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return
        if not rest:
            await ctx.reply(
                "Usage: `!leaderboard channel <#channel|id>` — e.g. `!leaderboard channel #leaderboard`"
            )
            return

        token = rest[0]
        mention = _CHANNEL_MENTION_RE.fullmatch(token)
        channel_id = mention.group(1) if mention else (token if token.isdigit() else "")
        if not channel_id:
            await ctx.reply("❌ Mention a channel (`#leaderboard`) or paste its ID.")
            return

        try:
            channel = await self.bot.fetch_channel(channel_id)
        except Exception:
            await ctx.reply("❌ Couldn't find that channel (or I can't see it).")
            return
        if channel.guild_id is not None and str(channel.guild_id) != str(ctx.guild_id):
            await ctx.reply("❌ That channel belongs to a different server.")
            return

        db.set_guild_setting(ctx.guild_id, "leaderboard_channel_id", str(channel.id))
        await ctx.reply(
            f"📊 The monthly leaderboard will be posted in {channel.mention} "
            "at noon on the 1st of each month."
        )

    async def _display_name(self, user_id: int | str) -> str:
        """Best-effort display name for a user id."""
        try:
            user = await self.bot.fetch_user(str(user_id))
            return user.display_name
        except Exception:
            return f"user {user_id}"


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(LevelsCog(bot))