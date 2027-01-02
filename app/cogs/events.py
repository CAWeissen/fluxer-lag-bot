"""Scheduled event posts — `!events channel` configures the announcements channel.

The posts themselves (server anniversary, year in review) live in the
scheduler; this cog owns the admin-facing channel configuration, mirroring
`!birthday channel` / `!leaderboard channel` (MANAGE_GUILD-gated, hidden
from non-admins).
"""
from __future__ import annotations

import re

import fluxer
from fluxer import Cog
from fluxer.checks import has_permission
from fluxer.enums import Permissions

from .. import db, permissions

_CHANNEL_MENTION_RE = re.compile(r"<#(\d{15,})>")

# Non-admins get a plain description; the channel subcommand is only shown to
# people who can actually use it (same gate as the command itself).
_USAGE_PUBLIC = (
    "**Events**\n"
    "Scheduled posts (server anniversary, year in review) go to an "
    "announcements channel chosen by an admin."
)
_USAGE_ADMIN = (
    "**Events**\n"
    "`!events channel <#channel|id>` — set the announcements channel (admin)"
)


class EventsCog(Cog):
    """Configure where scheduled event posts land."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def events(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Manage scheduled event posts. Usage: !events channel"""
        parts = args.split()
        sub = parts[0].lower() if parts else ""

        if sub == "channel":
            # Admin-only: wrap the impl in the library's permission check.
            # Call the wrapper with just (ctx, ...): it detects the ctx-first
            # form itself, and _set_channel is already bound to this cog.
            guard = has_permission(Permissions.MANAGE_GUILD)(self._set_channel)
            await guard(ctx, *parts[1:])
        else:
            is_admin = await permissions.is_guild_admin(ctx)
            await ctx.reply(_USAGE_ADMIN if is_admin else _USAGE_PUBLIC)

    # -- subcommands ---------------------------------------------------------

    async def _set_channel(self, ctx: fluxer.Message, *rest: str) -> None:
        """Configure the announcements channel (MANAGE_GUILD-gated)."""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return
        if not rest:
            await ctx.reply("Usage: `!events channel <#channel|id>` — e.g. `!events channel #announcements`")
            return

        token = rest[0]
        mention = _CHANNEL_MENTION_RE.fullmatch(token)
        channel_id = mention.group(1) if mention else (token if token.isdigit() else "")
        if not channel_id:
            await ctx.reply("❌ Mention a channel (`#announcements`) or paste its ID.")
            return

        try:
            channel = await self.bot.fetch_channel(channel_id)
        except Exception:
            await ctx.reply("❌ Couldn't find that channel (or I can't see it).")
            return
        if channel.guild_id is not None and str(channel.guild_id) != str(ctx.guild_id):
            await ctx.reply("❌ That channel belongs to a different server.")
            return

        db.set_guild_setting(ctx.guild_id, "announcements_channel_id", str(channel.id))
        await ctx.reply(f"📅 Event announcements will be posted in {channel.mention}.")


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(EventsCog(bot))