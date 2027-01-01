"""!mtg — Magic: The Gathering commands, powered by Scryfall.

One registered command with subcommands (same shape as !birthday):

    !mtg card <name>            card image, oracle text, set, prices, legality
    !mtg art <name> [border|card]  artwork crop, framed art, or full card
    !mtg price <name>           current market prices
    !mtg rulings <name>         official rulings for a card

Card data comes from Scryfall (free, no API key) via app/mtg.py. Like every
prefix command, !mtg never earns XP.
"""
from __future__ import annotations

import fluxer
from fluxer import Cog, Embed

from app.mtg import ScryfallClient, ScryfallError

_USAGE = (
    "**!mtg — Magic: The Gathering**\n"
    "`!mtg card <name>` — image, oracle text, set, prices, legality\n"
    "`!mtg art <name> [border|card]` — art crop, framed art, or full card\n"
    "`!mtg price <name>` — current market prices\n"
    "`!mtg rulings <name>` — official rulings for a card"
)

# Last token of !mtg art selects the image variant (default: bare art crop).
_ART_VARIANTS = {"": "art_crop", "border": "border_crop", "card": "large"}

# Embed accent colors, by mana color.
_COLOR = {"W": 0xE8E4D8, "U": 0x5A8FD8, "B": 0x3C3545, "R": 0xD85A50, "G": 0x5FA85F}
_MULTICOLOR = 0xC9A227
_COLORLESS = 0x8A8A94

_SOURCE = {"wotc": "Wizards of the Coast", "scryfall": "Scryfall"}

_MAX_RULINGS = 5


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _embed_color(card: dict) -> int:
    colors = card.get("colors") or []
    if len(colors) > 1:
        return _MULTICOLOR
    if not colors:
        return _COLORLESS
    return _COLOR.get(colors[0], _COLORLESS)


def _price_lines(prices: dict) -> list[str]:
    lines = []
    if prices.get("usd"):
        lines.append(f"**USD:** ${prices['usd']}")
    if prices.get("usd_foil"):
        lines.append(f"**USD foil:** ${prices['usd_foil']}")
    if prices.get("eur"):
        lines.append(f"**EUR:** €{prices['eur']}")
    if prices.get("tix"):
        lines.append(f"**TIX:** {prices['tix']}")
    return lines


class MtgCog(Cog):
    """Magic: The Gathering lookups via Scryfall."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)
        self._client = ScryfallClient()

    @Cog.command()
    async def mtg(self, ctx: fluxer.Message, *, args: str = "") -> None:
        """Magic lookups. Usage: !mtg card|art|price|rulings <name>"""
        parts = args.split()
        sub = parts[0].lower() if parts else ""
        rest = parts[1:]

        if sub == "card" and rest:
            await self._card(ctx, " ".join(rest))
        elif sub == "art":
            variant = ""
            if rest and rest[-1].lower() in ("border", "card"):
                variant = rest[-1].lower()
                rest = rest[:-1]
            if rest:
                await self._art(ctx, " ".join(rest), variant)
            else:
                await ctx.reply(_USAGE)
        elif sub == "price" and rest:
            await self._price(ctx, " ".join(rest))
        elif sub == "rulings" and rest:
            await self._rulings(ctx, " ".join(rest))
        else:
            await ctx.reply(_USAGE)

    # -- subcommands ---------------------------------------------------------

    async def _card(self, ctx: fluxer.Message, name: str) -> None:
        card = await self._lookup(ctx, name)
        if card is None:
            return

        embed = Embed(
            title=card.get("name"),
            url=card.get("scryfall_uri"),
            color=_embed_color(card),
        )
        oracle = _clip(card.get("oracle_text") or "", 1000)
        if oracle:
            embed.description = oracle

        type_line = card.get("type_line") or "—"
        if card.get("power") is not None:
            type_line += f" · {card.get('power')}/{card.get('toughness')}"
        embed.add_field(name="Type", value=type_line, inline=True)

        set_line = (
            f"{card.get('set_name', '?')} ({card.get('set', '?')}) "
            f"#{card.get('collector_number', '?')}"
        )
        if card.get("rarity"):
            set_line += f"\n{card['rarity'].title()}"
        embed.add_field(name="Set", value=set_line, inline=True)
        embed.add_field(name="Artist", value=card.get("artist") or "—", inline=True)

        prices = card.get("prices") or {}
        summary = " · ".join(
            bit
            for bit in (
                f"USD ${prices['usd']}" if prices.get("usd") else "",
                f"foil ${prices['usd_foil']}" if prices.get("usd_foil") else "",
                f"€{prices['eur']}" if prices.get("eur") else "",
            )
            if bit
        )
        embed.add_field(name="Prices", value=summary or "—", inline=True)

        legal = [
            fmt
            for fmt, status in (card.get("legalities") or {}).items()
            if status == "legal"
        ]
        if legal:
            embed.add_field(name="Legal in", value=_clip(", ".join(legal), 250))

        image = (card.get("image_uris") or {}).get("large")
        if image:
            embed.set_image(url=image)
        embed.set_footer(text="Card data & images: Scryfall")
        await ctx.reply(embed=embed)

    async def _art(self, ctx: fluxer.Message, name: str, variant: str) -> None:
        card = await self._lookup(ctx, name)
        if card is None:
            return

        uris = card.get("image_uris") or {}
        url = (
            uris.get(_ART_VARIANTS[variant])
            or uris.get("art_crop")
            or uris.get("large")
        )
        if not url:
            await ctx.reply(f"🃏 No artwork available for **{card.get('name', name)}**.")
            return

        embed = Embed(
            title=card.get("name"),
            url=card.get("scryfall_uri"),
            color=_embed_color(card),
        )
        embed.set_image(url=url)
        credit = " · ".join(b for b in (card.get("artist"), card.get("set_name")) if b)
        embed.set_footer(text=credit or "Scryfall")
        await ctx.reply(embed=embed)

    async def _price(self, ctx: fluxer.Message, name: str) -> None:
        card = await self._lookup(ctx, name)
        if card is None:
            return

        lines = _price_lines(card.get("prices") or {})
        embed = Embed(
            title=f"{card.get('name')} — prices",
            url=card.get("scryfall_uri"),
            color=_embed_color(card),
        )
        embed.description = (
            "\n".join(lines)
            if lines
            else "No market price listed for this card right now."
        )
        embed.set_footer(text="Prices via Scryfall (TCGplayer / Cardmarket)")
        await ctx.reply(embed=embed)

    async def _rulings(self, ctx: fluxer.Message, name: str) -> None:
        card = await self._lookup(ctx, name)
        if card is None:
            return

        try:
            rulings = await self._client.get_rulings(card.get("id", ""))
        except ScryfallError as exc:
            await ctx.reply(f"🃏 {exc}")
            return

        embed = Embed(
            title=f"Rulings — {card.get('name')}",
            url=card.get("scryfall_uri"),
            color=_embed_color(card),
        )
        if not rulings:
            embed.description = "No rulings recorded for this card."
        else:
            shown = rulings[-_MAX_RULINGS:][::-1]  # newest first
            if len(rulings) > len(shown):
                embed.description = (
                    f"Showing {len(shown)} of {len(rulings)} rulings (newest first)."
                )
            for ruling in shown:
                source = _SOURCE.get(
                    ruling.get("source", ""), (ruling.get("source") or "?").title()
                )
                embed.add_field(
                    name=f"{ruling.get('published_at', '?')} · {source}",
                    value=_clip(ruling.get("comment", ""), 600),
                )
        await ctx.reply(embed=embed)

    # -- helpers -------------------------------------------------------------

    async def _lookup(
        self, ctx: fluxer.Message, name: str
    ) -> dict | None:
        """Fetch a card, replying with an error (and returning None) on failure."""
        try:
            return await self._client.get_card(name)
        except ScryfallError as exc:
            await ctx.reply(f"🃏 {exc}")
            return None


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(MtgCog(bot))