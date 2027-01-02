"""Birthdays — `!birthday set/view/clear` plus the announcement channel.

The daily announcement itself lives in the scheduler (scheduler.py); this cog
owns the user-facing commands. Birthdays are stored globally per user (the
`birthdays` table has no guild column) — the bot serves a single guild, so
that keeps things simple.
"""
from __future__ import annotations

import re

import fluxer
from fluxer import Cog
from fluxer.checks import has_permission
from fluxer.enums import Permissions

from .. import db, permissions, utils

# <@123>, <@!123>, or a bare snowflake.
_USER_MENTION_RE = re.compile(r"<@!?(\d{15,})>")
_CHANNEL_MENTION_RE = re.compile(r"<#(\d{15,})>")

_USAGE_PUBLIC = (
    "**Birthday commands**\n"
    "`!birthday set <MM-DD> [YYYY]` — save your birthday (year optional)\n"
    "`!birthday view [@user]` — show your birthday or someone else's\n"
    "`!birthday clear` — delete your birthday"
)
# The channel subcommand is MANAGE_GUILD-gated; only show it to people who
# can actually use it (same gate as the command itself).
_USAGE_ADMIN = (
    _USAGE_PUBLIC
    + "\n`!birthday channel <#channel|id>` — set the announcement channel (admin)"
)


class BirthdayCog(Cog):
    """Store and show member birthdays."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def birthday(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Manage birthdays. Usage: !birthday set|view|clear|channel"""
        parts = args.split()
        sub = parts[0].lower() if parts else ""

        if sub == "set":
            await self._set(ctx, parts[1:])
        elif sub == "view":
            await self._view(ctx, args)
        elif sub == "clear":
            await self._clear(ctx)
        elif sub == "channel":
            # Admin-only: wrap the impl in the library's permission check.
            # Call the wrapper with just (ctx, ...): it detects the ctx-first
            # form itself, and _set_channel is already bound to this cog.
            guard = has_permission(Permissions.MANAGE_GUILD)(self._set_channel)
            await guard(ctx, *parts[1:])
        else:
            is_admin = await permissions.is_guild_admin(ctx)
            await ctx.reply(_USAGE_ADMIN if is_admin else _USAGE_PUBLIC)

    # -- subcommands ---------------------------------------------------------

    async def _set(self, ctx: fluxer.Message, rest: list[str]) -> None:
        if not rest:
            await ctx.reply("Usage: `!birthday set <MM-DD> [YYYY]` — e.g. `!birthday set 03-14`")
            return
        try:
            month, day, year = utils.parse_birthday_date(" ".join(rest))
        except ValueError as e:
            await ctx.reply(f"❌ {e}\nExample: `!birthday set 03-14` or `!birthday set 03-14 1992`")
            return

        db.set_birthday(ctx.author.id, month, day, year)
        rendered = utils.format_month_day(month, day)
        if year is not None:
            rendered += f", {year}"
        await ctx.reply(f"🎂 Saved — your birthday is **{rendered}**. I'll announce it in the server when the day comes!")

    async def _view(self, ctx: fluxer.Message, args: str) -> None:
        target_id: int | str = ctx.author.id
        match = _USER_MENTION_RE.search(args)
        if match:
            target_id = match.group(1)
        else:
            for token in args.split():
                if token.isdigit():
                    target_id = token
                    break

        try:
            user = await self.bot.fetch_user(str(target_id))
        except Exception:
            await ctx.reply("❌ Couldn't find that user.")
            return

        row = db.get_birthday(target_id)
        name = user.display_name
        if row is None:
            who = "You have" if str(target_id) == str(ctx.author.id) else f"**{name}** has"
            await ctx.reply(f"{who} no birthday saved. Set one with `!birthday set <MM-DD>`.")
            return

        rendered = utils.format_month_day(row["month"], row["day"])
        if row["year"] is not None:
            rendered += f", {row['year']}"
        await ctx.reply(f"🎂 **{name}**'s birthday is **{rendered}**.")

    async def _clear(self, ctx: fluxer.Message) -> None:
        if db.clear_birthday(ctx.author.id):
            await ctx.reply("🗑️ Deleted your birthday. It won't be announced anymore.")
        else:
            await ctx.reply("You don't have a birthday saved. Add one with `!birthday set <MM-DD>`.")

    async def _set_channel(self, ctx: fluxer.Message, *rest: str) -> None:
        """Configure the birthday announcement channel (MANAGE_GUILD-gated)."""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return
        if not rest:
            await ctx.reply("Usage: `!birthday channel <#channel|id>` — e.g. `!birthday channel #birthdays`")
            return

        token = rest[0]
        mention = _CHANNEL_MENTION_RE.fullmatch(token)
        channel_id = mention.group(1) if mention else (token if token.isdigit() else "")
        if not channel_id:
            await ctx.reply("❌ Mention a channel (`#birthdays`) or paste its ID.")
            return

        try:
            channel = await self.bot.fetch_channel(channel_id)
        except Exception:
            await ctx.reply("❌ Couldn't find that channel (or I can't see it).")
            return
        if channel.guild_id is not None and str(channel.guild_id) != str(ctx.guild_id):
            await ctx.reply("❌ That channel belongs to a different server.")
            return

        db.set_guild_setting(ctx.guild_id, "birthday_channel_id", str(channel.id))
        await ctx.reply(f"📣 Birthday announcements will be posted in {channel.mention}.")


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(BirthdayCog(bot))