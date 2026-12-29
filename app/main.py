"""Entry point: build the bot, load cogs, initialize storage, and run.

Run from the project root with:  python -m app.main
"""
from __future__ import annotations

import asyncio
import logging
import os

import fluxer

from . import config, db, scheduler

logger = logging.getLogger(__name__)

# MESSAGE_CONTENT is required to read command text; GUILD_MEMBERS is required
# for join events (rules gate / welcome). Both are privileged intents: enable
# them in the Fluxer developer portal for this bot, or the gateway will reject us.
_INTENTS = (
    fluxer.Intents.default()
    | fluxer.Intents.MESSAGE_CONTENT
    | fluxer.Intents.GUILD_MEMBERS
)

bot = fluxer.Bot(
    command_prefix=config.PREFIX,
    intents=_INTENTS,
    api_url=config.FLUXER_API_URL,  # None -> hosted fluxer.app (library default)
)


@bot.event
async def on_ready() -> None:
    if bot.user is not None:
        logger.info("Logged in as %s", bot.user.username)
    else:
        logger.warning("Logged in, but bot user is None.")


async def load_extensions() -> None:
    """Load every cog module under app/cogs."""
    cogs_dir = os.path.join(os.path.dirname(__file__), "cogs")
    for filename in sorted(os.listdir(cogs_dir)):
        if filename.endswith(".py") and not filename.startswith("__"):
            extension = f"app.cogs.{filename[:-3]}"
            await bot.load_extension(extension)
            logger.info("Loaded extension %s", extension)


def _apply_gateway_override() -> None:
    """Use GATEWAY_URL instead of the instance-discovered gateway URL.

    fluxer.py normally discovers the WebSocket URL via GET /gateway/bot on
    the API base. When GATEWAY_URL is set, stub that discovery response --
    the Gateway only reads the "url" field from it -- so no REST call (and
    no discovery dependency) is involved in connecting.
    """
    url = config.GATEWAY_URL
    if not url:
        return

    async def get_gateway_bot(self: fluxer.HTTPClient) -> dict:
        return {"url": url}

    fluxer.HTTPClient.get_gateway_bot = get_gateway_bot  # type: ignore[method-assign]


async def main() -> None:
    config.require_token()
    logging.basicConfig(level=config.LOG_LEVEL)
    if config.FLUXER_API_URL:
        logger.info("Using custom Fluxer instance API: %s", config.FLUXER_API_URL)
    if config.GATEWAY_URL:
        logger.info("Using manual gateway URL: %s", config.GATEWAY_URL)
        _apply_gateway_override()
    if config.GATEWAY_PRESENCE_ENABLED:
        logger.warning(
            "GATEWAY_PRESENCE_ENABLED is on, but fluxer.py never sends presence "
            "automatically (IDENTIFY carries no presence field), so it has no "
            "effect."
        )
    db.init_db()
    sched = scheduler.Scheduler(bot)
    await sched.start()
    await load_extensions()
    try:
        await bot.start(config.BOT_TOKEN)
    finally:
        await sched.stop()


if __name__ == "__main__":
    asyncio.run(main())