"""The LAG ping game — the bot's first feature and a handy smoke test."""
from __future__ import annotations

import fluxer
from fluxer import Cog

from .. import utils


class LagCog(Cog):
    """Randomized, LAG-themed ping rolls."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def lag(self, msg: fluxer.Message) -> None:
        """Roll a randomized ping and characterize it. Usage: !lag"""
        ms, label, emoji = utils.roll_ping()
        await msg.reply(f"{emoji} **{ms}ms** — {label}")


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(LagCog(bot))