"""Entry point: build the bot, load cogs, initialize storage, and run.

Run from the project root with:  python -m app.main
"""
from __future__ import annotations

import asyncio
import logging
import os

import fluxer

from . import config, db

logger = logging.getLogger(__name__)

# MESSAGE_CONTENT is required to read command text; GUILD_MEMBERS is required
# for join events (rules gate / welcome). Both are privileged intents: enable
# them in the Fluxer developer portal for this bot, or the gateway will reject us.
_INTENTS = (
    fluxer.Intents.default()
    | fluxer.Intents.MESSAGE_CONTENT
    | fluxer.Intents.GUILD_MEMBERS
)

bot = fluxer.Bot(command_prefix=config.PREFIX, intents=_INTENTS)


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


async def main() -> None:
    config.require_token()
    logging.basicConfig(level=config.LOG_LEVEL)
    db.init_db()
    # Scheduler wiring (birthdays/anniversaries) lands in a later phase.
    await load_extensions()
    await bot.start(config.BOT_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())