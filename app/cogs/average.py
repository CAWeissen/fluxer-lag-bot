"""!average — a cheeky readout of just how average you are.

LAG = League of Average Gamers, so everyone is some flavor of average.
"""
from __future__ import annotations

import fluxer
from fluxer import Cog

from .. import utils


class AverageCog(Cog):
    """Randomized, cheeky 'how average are you' verdicts."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def average(self, msg: fluxer.Message) -> None:
        """Roll a cheeky verdict on how average you are. Usage: !average"""
        verdict, quip = utils.roll_average()
        await msg.reply(f"📊 **{verdict}** — {quip}")


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(AverageCog(bot))