"""`!wrapped` — toggle the individual year-in-review DM.

One toggle, no subcommands: running it flips opt-in/opt-out and replies with
the new state. The review itself is delivered by the scheduler on Jan 1 (see
app/wrapped.py) — there's no on-demand view, so nobody can run it "too early"
and get a partial year.
"""
from __future__ import annotations

import fluxer
from fluxer import Cog

from .. import db

_USAGE = (
    "**Wrapped** — your personal year in review\n"
    "A recap of your year on LAG, delivered as a DM on Jan 1.\n"
    "`!wrapped` toggles it — you'll only get it if you want it."
)


class WrappedCog(Cog):
    """Toggle the individual year-in-review DM."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)

    @Cog.command()
    async def wrapped(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Toggle your year-in-review DM. Usage: !wrapped"""
        if ctx.guild_id is None:
            await ctx.reply("This command can only be used in a server.")
            return
        if args.strip():
            await ctx.reply(_USAGE)
            return

        on = not db.is_wrapped_opted_in(ctx.guild_id, ctx.author.id)
        db.set_wrapped_optin(ctx.guild_id, ctx.author.id, on)
        if on:
            await ctx.reply(
                "🎁 You're in! Your personal year in review will arrive as a "
                "DM on Jan 1. (`!wrapped` to turn it off)"
            )
        else:
            await ctx.reply(
                "👍 Opted out — no more year in review DMs. "
                "(`!wrapped` to change your mind)"
            )


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(WrappedCog(bot))