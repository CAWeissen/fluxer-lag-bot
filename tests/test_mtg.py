"""Tests for the !mtg commands (Scryfall-backed).

All Scryfall I/O is faked — these tests never touch the network. They cover
subcommand dispatch, argument parsing (multi-word card names, the art
variant token), embed content, and every error path.

Run directly: .venv/bin/python tests/test_mtg.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (the mtg
# cog needs no DB, but the convention keeps suites hermetic).
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_mtg.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402
from fluxer import Embed  # noqa: E402

from app import db  # noqa: E402
from app.cogs.mtg import MtgCog  # noqa: E402
from app.mtg import ScryfallClient, ScryfallError  # noqa: E402

_CARD = {
    "id": "7673784e-db4b-43a1-8d55-1bb9fc1e284f",
    "name": "Lightning Bolt",
    "scryfall_uri": "https://scryfall.com/card/msc/806/lightning-bolt",
    "colors": ["R"],
    "type_line": "Instant",
    "oracle_text": "Lightning Bolt deals 3 damage to any target.",
    "artist": "Mark Poole",
    "set": "msc",
    "set_name": "Some Set",
    "collector_number": "806",
    "rarity": "common",
    "mana_cost": "{R}",
    "prices": {"usd": "0.90", "usd_foil": "4.30", "eur": "2.15", "tix": "0.02"},
    "legalities": {
        "standard": "not_legal",
        "timeless": "legal",
        "gladiator": "legal",
        "pioneer": "not_legal",
    },
    "image_uris": {
        "art_crop": "https://cards.scryfall.io/art_crop/x.jpg",
        "border_crop": "https://cards.scryfall.io/border_crop/x.jpg",
        "large": "https://cards.scryfall.io/large/x.jpg",
    },
}

_RULINGS = [
    {"source": "scryfall", "published_at": "2015-01-19", "comment": "Old ruling."},
    {"source": "wotc", "published_at": "2020-11-10", "comment": "New ruling."},
]


class _FakeClient:
    """Stands in for ScryfallClient: records calls, returns canned data."""

    def __init__(self, card=None, rulings=None, error=None):
        self.card = _CARD if card is None else card
        self.rulings = _RULINGS if rulings is None else rulings
        self.error = error
        self.card_calls: list[str] = []
        self.ruling_calls: list[str] = []

    async def get_card(self, name: str):
        self.card_calls.append(name)
        if self.error is not None:
            raise self.error
        return self.card

    async def get_rulings(self, card_id: str):
        self.ruling_calls.append(card_id)
        return self.rulings

    async def close(self) -> None:
        pass


class _FakeCtx:
    def __init__(self) -> None:
        # (content, embed_dict_or_None) per reply
        self.replies: list[tuple[str | None, dict | None]] = []

    async def reply(self, content=None, *, embed=None, **kwargs) -> None:
        if isinstance(embed, Embed):
            embed = embed.to_dict()
        self.replies.append((content, embed))


async def _run(args: str, client: _FakeClient | None = None):
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.mtg")
    cog = bot.get_cog("MtgCog")
    assert isinstance(cog, MtgCog)
    if client is not None:
        cog._client = client
    ctx = _FakeCtx()
    await cog.mtg(ctx, args=args)
    return ctx, client


def _fields(embed: dict) -> dict[str, str]:
    return {f["name"]: f["value"] for f in embed.get("fields", [])}


# -- tests -------------------------------------------------------------------


async def _usage_cases() -> None:
    for args in ("", "bogus x", "card", "price", "rulings", "art border"):
        ctx, client = await _run(args)
        assert len(ctx.replies) == 1, (args, ctx.replies)
        content, embed = ctx.replies[0]
        assert embed is None, args
        assert "!mtg" in (content or ""), (args, content)
        # Usage paths must not hit Scryfall at all.
        if client is None:
            continue
        assert not client.card_calls, args


async def _card_case() -> None:
    client = _FakeClient()
    ctx, _ = await _run("card lightning bolt", client)
    assert client.card_calls == ["lightning bolt"], client.card_calls
    content, embed = ctx.replies[0]
    assert content is None and embed is not None
    assert embed["title"] == "Lightning Bolt"
    assert embed["url"] == _CARD["scryfall_uri"]
    assert embed["description"] == _CARD["oracle_text"]
    assert embed["image"]["url"] == _CARD["image_uris"]["large"]
    assert embed["color"] == 0xD85A50  # red
    fields = _fields(embed)
    assert fields["Type"] == "Instant"
    assert "Some Set (msc) #806" in fields["Set"]
    assert fields["Artist"] == "Mark Poole"
    assert fields["Prices"] == "USD $0.90 · foil $4.30 · €2.15"
    assert fields["Legal in"] == "timeless, gladiator"


async def _card_multicolor_and_pt() -> None:
    card = dict(_CARD, colors=["W", "U"], power="2", toughness="2", type_line="Creature — Unicorn")
    ctx, _ = await _run("card some creature", _FakeClient(card=card))
    _, embed = ctx.replies[0]
    assert embed["color"] == 0xC9A227  # multicolored
    assert _fields(embed)["Type"] == "Creature — Unicorn · 2/2"


async def _art_variants() -> None:
    cases = [
        ("art lightning bolt", "art_crop"),
        ("art lightning bolt border", "border_crop"),
        ("art lightning bolt card", "large"),
    ]
    for args, variant in cases:
        client = _FakeClient()
        ctx, _ = await _run(args, client)
        assert client.card_calls == ["lightning bolt"], (args, client.card_calls)
        _, embed = ctx.replies[0]
        assert embed["image"]["url"] == _CARD["image_uris"][variant], args
        assert "Mark Poole" in embed["footer"]["text"], args


async def _price_case() -> None:
    ctx, _ = await _run("price lightning bolt", _FakeClient())
    _, embed = ctx.replies[0]
    assert embed["title"] == "Lightning Bolt — prices"
    for line in ("**USD:** $0.90", "**USD foil:** $4.30", "**EUR:** €2.15", "**TIX:** 0.02"):
        assert line in embed["description"], line


async def _price_missing_case() -> None:
    card = dict(_CARD, prices={"usd": None, "usd_foil": None, "eur": None, "tix": None})
    ctx, _ = await _run("price some card", _FakeClient(card=card))
    _, embed = ctx.replies[0]
    assert embed["description"] == "No market price listed for this card right now."


async def _rulings_case() -> None:
    client = _FakeClient()
    ctx, _ = await _run("rulings lightning bolt", client)
    assert client.ruling_calls == [_CARD["id"]], client.ruling_calls
    _, embed = ctx.replies[0]
    assert embed["title"] == "Rulings — Lightning Bolt"
    fields = embed["fields"]
    # Newest first; sources rendered readably.
    assert fields[0]["name"] == "2020-11-10 · Wizards of the Coast"
    assert fields[0]["value"] == "New ruling."
    assert fields[1]["name"] == "2015-01-19 · Scryfall"


async def _rulings_empty_case() -> None:
    ctx, _ = await _run("rulings lightning bolt", _FakeClient(rulings=[]))
    _, embed = ctx.replies[0]
    assert embed["description"] == "No rulings recorded for this card."
    assert not embed.get("fields")


async def _rulings_overflow_case() -> None:
    many = [
        {"source": "wotc", "published_at": f"2020-01-{d:02d}", "comment": f"Ruling {d}."}
        for d in range(1, 8)
    ]
    ctx, _ = await _run("rulings lightning bolt", _FakeClient(rulings=many))
    _, embed = ctx.replies[0]
    assert embed["description"] == "Showing 5 of 7 rulings (newest first)."
    assert len(embed["fields"]) == 5
    assert embed["fields"][0]["name"].startswith("2020-01-07")


async def _error_case() -> None:
    client = _FakeClient(error=ScryfallError('No card found matching "nope".'))
    ctx, _ = await _run("card nope", client)
    content, embed = ctx.replies[0]
    assert embed is None
    assert content.startswith("🃏") and "No card found" in content, content
    # Rulings errors surface the same way.
    ctx2, _ = await _run("rulings nope", client)
    assert ctx2.replies[0][0].startswith("🃏")


async def _client_cache() -> None:
    """The real client's TTL cache, without any network."""
    import time

    client = ScryfallClient()
    assert client._cache_get("k") is None
    client._cache_put("k", {"name": "x"})
    assert client._cache_get("k") == {"name": "x"}
    # Expired entries are dropped.
    client._cache["k"] = (time.monotonic() - 99999, "stale")
    assert client._cache_get("k") is None
    # The cache stays bounded.
    for i in range(300):
        client._cache_put(f"c{i}", i)
    assert len(client._cache) <= 256


def test_mtg_commands():
    asyncio.run(_usage_cases())
    asyncio.run(_card_case())
    asyncio.run(_card_multicolor_and_pt())
    asyncio.run(_art_variants())
    asyncio.run(_price_case())
    asyncio.run(_price_missing_case())
    asyncio.run(_rulings_case())
    asyncio.run(_rulings_empty_case())
    asyncio.run(_rulings_overflow_case())
    asyncio.run(_error_case())
    asyncio.run(_client_cache())


if __name__ == "__main__":
    try:
        test_mtg_commands()
        print("PASS mtg: card/art/price/rulings dispatch, embeds, and errors (offline)")
    finally:
        try:
            os.unlink(os.environ["DATABASE_PATH"])
        except OSError:
            pass