"""Minimal Scryfall client for the !mtg commands.

Scryfall (https://scryfall.com/docs/api) is free and needs no API key, but
it requires a descriptive User-Agent and polite rate limiting (10 requests/
second on the endpoints used here). We send the required headers and cache
name/rulings lookups in memory, so repeat queries are instant and the bot
stays well under the limit.
"""
from __future__ import annotations

import time
from typing import Any

import aiohttp

BASE_URL = "https://api.scryfall.com"
USER_AGENT = "lag-bot/1.0 (chat.lags.gg LAG bot)"
_TIMEOUT = aiohttp.ClientTimeout(total=10)
_CACHE_TTL = 600.0  # seconds; card/rulings data changes at most daily
_CACHE_MAX = 256


class ScryfallError(Exception):
    """A Scryfall lookup failed (not found, rate-limited, or unreachable)."""


class ScryfallClient:
    """Tiny async wrapper over the Scryfall endpoints the bot uses."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[str, tuple[float, Any]] = {}

    async def get_card(self, name: str) -> dict[str, Any]:
        """Look up one card by name — exact match first, then fuzzy."""
        key = f"card:{name.casefold()}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        for param in ("exact", "fuzzy"):
            try:
                card = await self._get("/cards/named", {param: name})
            except ScryfallError:
                continue  # exact miss: try the fuzzy endpoint
            self._cache_put(key, card)
            return card
        raise ScryfallError(f'No card found matching "{name}".')

    async def get_rulings(self, card_id: str) -> list[dict[str, Any]]:
        """Official rulings for a card, oldest first (Scryfall's order)."""
        key = f"rulings:{card_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        rulings = (await self._get(f"/cards/{card_id}/rulings")).get("data", [])
        self._cache_put(key, rulings)
        return rulings

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    # -- internals ----------------------------------------------------------

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=_TIMEOUT,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                },
            )
        try:
            async with self._session.get(BASE_URL + path, params=params) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, OSError) as exc:
            raise ScryfallError(
                "Scryfall is not responding right now — try again shortly."
            ) from exc
        if resp.status != 200:
            details = data.get("details") if isinstance(data, dict) else None
            raise ScryfallError(details or f"Scryfall request failed (HTTP {resp.status}).")
        return data

    def _cache_get(self, key: str) -> Any | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        stored_at, value = entry
        if time.monotonic() - stored_at > _CACHE_TTL:
            del self._cache[key]
            return None
        return value

    def _cache_put(self, key: str, value: Any) -> None:
        if len(self._cache) >= _CACHE_MAX:
            self._cache.clear()  # crude but bounded; entries are cheap to refetch
        self._cache[key] = (time.monotonic(), value)