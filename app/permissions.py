"""Cog-side permission helpers.

`is_guild_admin` mirrors the gate used by `fluxer.checks.has_permission(
Permissions.MANAGE_GUILD)` (guild owner and ADMINISTRATOR bypass), so what
admins *see* (e.g. in `!help`) always matches what they can *do*.
"""
from __future__ import annotations

import asyncio
import logging

from fluxer.enums import Permissions

log = logging.getLogger(__name__)


async def is_guild_admin(ctx) -> bool:
    """True if `ctx.author` can manage the guild.

    Same rules as the MANAGE_GUILD command guard: the guild owner always
    passes, a role with ADMINISTRATOR always passes, otherwise the member's
    effective permissions must include MANAGE_GUILD. Any problem (DM, HTTP
    failure, missing client) means "not admin" — callers hide admin-only
    affordances rather than erroring.
    """
    if getattr(ctx, "guild_id", None) is None:
        return False
    http = getattr(ctx, "_http", None)
    if http is None:
        return False

    try:
        guild_data, member_data, roles_data = await asyncio.gather(
            http.get_guild(ctx.guild_id),
            http.get_guild_member(ctx.guild_id, ctx.author.id),
            http.get_guild_roles(ctx.guild_id),
        )
    except Exception:
        log.debug("Admin check failed for guild %s; assuming not admin.", ctx.guild_id, exc_info=True)
        return False

    # Guild owner bypasses everything (same as the library's check).
    if ctx.author.id == int(guild_data["owner_id"]):
        return True

    member_role_ids = {int(r) for r in member_data.get("roles", [])}
    computed = 0
    for role in roles_data:
        role_id = int(role["id"])
        if role_id == int(ctx.guild_id) or role_id in member_role_ids:
            computed |= int(role["permissions"])

    return bool(
        computed & Permissions.ADMINISTRATOR
        or (computed & int(Permissions.MANAGE_GUILD)) == int(Permissions.MANAGE_GUILD)
    )