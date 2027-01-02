"""!help — list every available command, grouped by feature.

The list is curated here (descriptions and grouping) rather than introspected,
so it stays human-friendly; tests/test_help.py asserts every registered
command is covered, so the two can't drift apart. Admin-only subcommands
(e.g. `!birthday channel`) are listed only for members who can manage the
guild — matching the permission gate on the commands themselves.
"""
from __future__ import annotations

import fluxer
from fluxer import Cog

from .. import permissions


def _build_help(is_admin: bool) -> str:
    # Admin-only subcommands are listed only for members who can use them
    # (same MANAGE_GUILD gate as the commands themselves).
    birthday_admin = (
        "`!birthday channel <#channel|id>` — set the announcement channel\n"
        if is_admin
        else ""
    )
    leaderboard_admin = (
        "`!leaderboard channel <#channel|id>` — set the monthly leaderboard "
        "channel\n"
        if is_admin
        else ""
    )
    events_admin = (
        "`!events channel <#channel|id>` — set the announcements channel\n"
        if is_admin
        else ""
    )
    return (
        "**LAG bot commands**\n"
        "\n"
        "**Fun**\n"
        "`!lag` — roll a randomized, LAG-themed ping\n"
        "`!average` — a cheeky verdict on how average you are\n"
        "\n"
        "**Dice**\n"
        "`!d4` `!d6` `!d8` `!d10` `!d12` `!d20` `!d100` — roll that die\n"
        "`!statroll` — roll 1-20 for STR/DEX/CON/INT/WIS/CHA\n"
        "\n"
        "**Magic: The Gathering**\n"
        "`!mtg` — card, art, price, and rulings lookups\n"
        "\n"
        "**Birthdays**\n"
        "`!birthday` — manage your birthday: set, view, clear\n"
        f"{birthday_admin}"
        "\n"
        "**Levels & achievements**\n"
        "`!rank [@user]` — your level, rank, XP progress, and streak\n"
        "`!achievements [@user]` — your unlocked achievements\n"
        "`!leaderboard` — the server's top 10 chatters\n"
        f"{leaderboard_admin}"
        "\n"
        "**Events**\n"
        "`!events` — scheduled posts (anniversary, year in review)\n"
        f"{events_admin}"
        "`!wrapped` — toggle your personal year in review (DM, Jan 1)\n"
        "\n"
        "**General**\n"
        "`!help` — this list\n"
        "\n"
        "Just chatting earns XP — level-ups and achievements arrive via DM."
    )


class HelpCog(Cog):
    """Command listing."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def help(self, ctx: fluxer.Message) -> None:
        """List all available commands. Usage: !help"""
        is_admin = await permissions.is_guild_admin(ctx)
        await ctx.reply(_build_help(is_admin))


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(HelpCog(bot))