"""Dice — roleplaying dice commands (!d4 ... !d100).

One command per die shape, D&D style: !d4, !d6, !d8, !d10, !d12, !d20,
!d100. Each rolls one die with a uniform result in [1, sides]. Dice rolls
are commands, so they never earn XP (the message pipeline skips anything
starting with the prefix).
"""
from __future__ import annotations

import random

import fluxer
from fluxer import Cog

DICE_SIDES = (4, 6, 8, 10, 12, 20, 100)

# The six D&D ability categories for !statroll (1-20 each).
DND_STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")


def _make_roll(sides: int):
    """Build the command handler for a d{sides}."""

    @Cog.command(f"d{sides}")
    async def roll(self: "DiceCog", msg: fluxer.Message) -> None:
        f"""Roll a d{sides}. Usage: !d{sides}"""
        result = random.randint(1, sides)
        await msg.reply(f"🎲 **d{sides}:** {result}")

    return roll


class DiceCog(Cog):
    """Roleplaying dice: !d4, !d6, !d8, !d10, !d12, !d20, !d100, !statroll."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    d4 = _make_roll(4)
    d6 = _make_roll(6)
    d8 = _make_roll(8)
    d10 = _make_roll(10)
    d12 = _make_roll(12)
    d20 = _make_roll(20)
    d100 = _make_roll(100)

    @Cog.command()
    async def statroll(self, msg: fluxer.Message) -> None:
        """Roll 1-20 for the six D&D stats. Usage: !statroll"""
        values = [random.randint(1, 20) for _ in DND_STATS]
        table = (
            "|" + "|".join(DND_STATS) + "|\n"
            "|-|-|-|-|-|-|\n"
            "|" + "|".join(str(v) for v in values) + "|"
        )
        await msg.reply(f"🎲 **Stat roll**\n{table}")


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(DiceCog(bot))