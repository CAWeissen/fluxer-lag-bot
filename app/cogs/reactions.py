"""Reaction stats — count reactions given, per user per guild per year (no commands).

A passive listener: every MESSAGE_REACTION_ADD in a server increments the
reaction-given counter (`reaction_givens`, keyed by the guild-local year) and
the reaction count on the message itself (`message_reactions`). Removals are
never counted — 'reactions given' is an activity stat, not the current
reaction count on messages. Bots (including ourselves) are ignored, same
rule as voice tracking.

The counters feed the server year-in-review post (total reactions + top
emojis, summed across members) and the individual wrapped reviews (a
member's own top emojis, and their most-reacted message); they start
accumulating at deploy — nothing can be backfilled.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import fluxer
from fluxer import Cog

from .. import config, db, utils


class ReactionsCog(Cog):
    """Count reactions given (feeds the year in review)."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)
        self._bot_cache: dict[str, bool] = {}

    @Cog.listener()
    async def on_raw_reaction_add(self, event: Any) -> None:
        """Record one reaction given in a server."""
        if event.guild_id is None:
            return  # DM reactions aren't server activity
        if await self._is_bot(event.user_id):
            return

        emoji = event.emoji
        if emoji.is_custom_emoji:
            key = f"custom:{emoji.id}"
        else:
            key = emoji.name or emoji.unicode or "?"
        display = str(emoji)

        local = datetime.now(timezone.utc).astimezone(
            utils.resolve_tz(config.GUILD_TIMEZONE)
        )
        db.record_reaction_given(event.guild_id, event.user_id, local.year, key, display)
        # Also count the add on the message itself ('top message of the year').
        # Messages that were never logged (predating the log) simply never
        # surface in a review; the increment is harmless either way.
        db.record_message_reaction(event.guild_id, event.message_id)

    async def _is_bot(self, user_id: int | str) -> bool:
        """True if the user is a bot (cached; fetch failure -> assume human).

        Same philosophy as the voice cog: briefly counting one bot's
        reactions is better than blocking every event on a lookup.
        """
        uid = str(user_id)
        cached = self._bot_cache.get(uid)
        if cached is not None:
            return cached
        try:
            user = await self.bot.fetch_user(uid)
        except Exception:
            return False  # can't tell yet; don't cache, retry next event
        is_bot = bool(getattr(user, "bot", False))
        self._bot_cache[uid] = is_bot
        return is_bot


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(ReactionsCog(bot))