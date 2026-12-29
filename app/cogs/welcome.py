"""Welcome — DM a greeting when a member joins, and track join dates.

Per the project's "announce by DM" principle (PLAN.md §5), the welcome goes
to the new member directly instead of a channel — no channel configuration
needed. The join date recorded here also powers join anniversaries
(scheduler.py), so a one-shot REST backfill runs on startup for members who
joined before the bot existed.

The gateway fires `on_member_join` with the raw GUILD_MEMBER_ADD payload;
GuildMember.from_data() parses it (nested user, joined_at, guild_id).
"""
from __future__ import annotations

import logging

import fluxer
from fluxer import Cog, Embed, GuildMember

from .. import config, db

log = logging.getLogger(__name__)

_WELCOME_COLOR = 0x57F287

# Backfill pagination guard: pages of 100 members, at most 20 pages (2,000).
_BACKFILL_PAGE_SIZE = 100
_BACKFILL_MAX_PAGES = 20


def render_welcome(template: str, *, member: str, server: str) -> str:
    """Fill the {member}/{server} placeholders in a welcome template.

    A malformed template (bad placeholder, stray braces) falls back to the
    default so a typo in .env can never break the join flow.
    """
    try:
        return template.format(member=member, server=server)
    except (KeyError, IndexError, ValueError):
        log.warning("WELCOME_TEMPLATE failed to render — using the default template.")
        return config.DEFAULT_WELCOME_TEMPLATE.format(member=member, server=server)


class WelcomeCog(Cog):
    """DM new members a welcome and keep join dates up to date."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)
        self._backfill_done = False

    # -- join events ---------------------------------------------------------

    @Cog.listener()
    async def on_member_join(self, data: dict) -> None:
        """Record the join (for anniversaries) and DM the member a welcome."""
        try:
            member = GuildMember.from_data(data)
        except (KeyError, TypeError, ValueError):
            log.exception("Unparseable member-join payload; skipping welcome.")
            return
        if member.user.bot:
            return  # bots don't get welcomed
        if member.guild_id is None:
            log.warning("Member-join payload missing guild id; skipping.")
            return

        # Record first: even if the DM fails, the anniversary clock starts.
        db.record_member_join(member.guild_id, member.user.id, member.joined_at)
        await self._dm_welcome(member)

    async def _dm_welcome(self, member: GuildMember) -> None:
        guild = self.bot.get_guild(member.guild_id) if member.guild_id else None
        server_name = guild.name if guild is not None and guild.name else "the server"
        text = render_welcome(
            config.WELCOME_TEMPLATE,
            member=member.display_name,
            server=server_name,
        )
        embed = Embed(title="👋 Welcome!", description=text, color=_WELCOME_COLOR)
        try:
            # fetch_user gives a User bound to the HTTP client (the event's
            # parsed user is not); joins are rare, so one extra call is fine.
            user = await self.bot.fetch_user(str(member.user.id))
            await user.send(embed=embed)
        except Exception:
            log.warning(
                "Could not DM a welcome to %s (DMs closed?).", member.display_name
            )

    # -- join-date backfill ----------------------------------------------------

    @Cog.listener()
    async def on_ready(self) -> None:
        """One-shot backfill so anniversaries work for existing members."""
        if self._backfill_done:
            return
        self._backfill_done = True
        for guild in self.bot.guilds:
            try:
                count = await self._backfill_guild(guild.id)
            except Exception:
                # Allow a retry on the next connect instead of giving up.
                self._backfill_done = False
                log.exception("Member backfill failed for guild %s.", guild.id)
                continue
            log.info(
                "Member backfill: %d join dates recorded for %s.",
                count,
                guild.name or guild.id,
            )

    async def _backfill_guild(self, guild_id: int | str) -> int:
        """Page through GET /guilds/{id}/members, recording join dates."""
        http = self.bot._http  # no public Bot wrapper for member listing
        if http is None:
            raise RuntimeError("Bot has no HTTP client yet")

        recorded = 0
        after: str | None = None
        for _ in range(_BACKFILL_MAX_PAGES):
            page = await http.get_guild_members(
                guild_id, limit=_BACKFILL_PAGE_SIZE, after=after
            )
            if not page:
                break
            for raw in page:
                try:
                    member = GuildMember.from_data(raw, http)
                except (KeyError, TypeError, ValueError):
                    continue  # skip malformed members, keep paging
                if member.joined_at is None:
                    continue
                db.upsert_member_join(guild_id, member.user.id, member.joined_at)
                recorded += 1
            if len(page) < _BACKFILL_PAGE_SIZE:
                break
            try:
                after = str(page[-1]["user"]["id"])
            except (KeyError, TypeError):
                break  # no cursor for the next page — stop here
        else:
            log.warning(
                "Member backfill hit the %d-page cap for guild %s; "
                "some join dates may be missing.",
                _BACKFILL_MAX_PAGES,
                guild_id,
            )
        return recorded


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(WelcomeCog(bot))