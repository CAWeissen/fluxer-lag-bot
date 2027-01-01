"""!help — list every available command, grouped by feature.

The list is curated here (descriptions and grouping) rather than introspected,
so it stays human-friendly; tests/test_help.py asserts every registered
command is covered, so the two can't drift apart.
"""
from __future__ import annotations

import fluxer
from fluxer import Cog

_HELP = (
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
    "`!mtg card <name>` — card image, oracle text, set, prices\n"
    "`!mtg art <name> [border|card]` — artwork crop, framed, or full card\n"
    "`!mtg price <name>` — current market prices\n"
    "`!mtg rulings <name>` — official rulings for a card\n"
    "\n"
    "**Birthdays**\n"
    "`!birthday set <MM-DD> [YYYY]` — save your birthday (year optional)\n"
    "`!birthday view [@user]` — show your birthday or someone else's\n"
    "`!birthday clear` — delete your birthday\n"
    "`!birthday channel <#channel|id>` — set the announcement channel (admin)\n"
    "\n"
    "**Levels & achievements**\n"
    "`!rank [@user]` — your level, rank, XP progress, and streak\n"
    "`!achievements [@user]` — your unlocked achievements\n"
    "`!leaderboard` — the server's top 10 chatters\n"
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
        await ctx.reply(_HELP)


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(HelpCog(bot))