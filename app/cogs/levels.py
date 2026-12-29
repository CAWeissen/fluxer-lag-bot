"""Leveling — XP for chatting, level-up DMs, `!rank` and `!leaderboard`.

Every non-bot, non-command message in a server counts toward the sender's
message total; XP is additionally awarded at most once per
`config.XP_COOLDOWN_SECONDS`. Level curve: `level = floor(sqrt(xp / 100))`
(see utils.xp_for_level). Level-ups are announced via DM (logged, not
retried, if DMs are closed) — rewards are bragging rights only, no perks.

The `xp` table is keyed by (user_id, guild_id), so each server tracks its
own leaderboard. The DB layer is synchronous, so the read-compute-write in
`on_message` has no await points and cannot interleave with itself.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone

import fluxer
from fluxer import Cog, Embed

from .. import config, db, utils

log = logging.getLogger(__name__)

# <@123>, <@!123>, or a bare snowflake.
_USER_MENTION_RE = re.compile(r"<@!?(\d{15,})>")

_LEVELUP_COLOR = 0x5865F2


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
        """Count eligible messages and award XP (with a cooldown)."""
        if message.author.bot:
            return
        guild_id = self._guild_id_of(message)
        if guild_id is None:
            return  # DMs don't earn XP
        if message.content.startswith(config.PREFIX):
            return  # commands don't earn XP

        now = datetime.now(timezone.utc)
        row = db.get_xp(message.author.id, guild_id)
        old_xp = row["xp"] if row else 0
        old_level = row["level"] if row else 0
        messages = (row["messages"] if row else 0) + 1

        last_at = row["last_xp_gain_at"] if row else None
        granted = utils.cooldown_elapsed(last_at, now, config.XP_COOLDOWN_SECONDS)
        gain = utils.roll_xp_gain() if granted else 0
        new_xp = old_xp + gain
        new_level = utils.level_for_xp(new_xp)
        last_at = now.isoformat() if granted else last_at

        db.record_xp_message(
            message.author.id,
            guild_id,
            xp=new_xp,
            level=new_level,
            messages=messages,
            last_xp_gain_at=last_at,
        )

        if new_level > old_level:
            await self._announce_level_up(message.author, new_level, new_xp)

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
        await ctx.reply(
            f"📊 **{name}** — Level **{level}**{rank_line}\n"
            f"{bar} {row['xp'] - base}/{span} XP into level {level + 1} "
            f"({row['xp']} XP total)\n"
            f"💬 {row['messages']} messages counted"
        )

    @Cog.command()
    async def leaderboard(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Show the server's top chatters. Usage: !leaderboard"""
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

        lines = []
        for i, (row, name) in enumerate(zip(rows, names), start=1):
            if isinstance(name, Exception):
                name = f"user {row['user_id']}"
            medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"`{i}.`")
            you = " ◀ you" if str(row["user_id"]) == str(ctx.author.id) else ""
            lines.append(
                f"{medal} **{name}** — Level {row['level']}, {row['xp']} XP{you}"
            )
        await ctx.reply("🏆 **LAG Leaderboard**\n" + "\n".join(lines))

    async def _display_name(self, user_id: int | str) -> str:
        """Best-effort display name for a user id."""
        try:
            user = await self.bot.fetch_user(str(user_id))
            return user.display_name
        except Exception:
            return f"user {user_id}"


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(LevelsCog(bot))