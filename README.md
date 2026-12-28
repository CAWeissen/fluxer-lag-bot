# LAG Bot

A Discord-style bot for the **LAG** server, built on
[fluxer.py](https://github.com/akarealemil/fluxer.py) (a discord.py-style wrapper for the
Fluxer API). It gates the server behind rules acceptance, rolls LAG-themed pings, watches
birthdays, levels up active members (via DM), and more.

See [PLAN.md](PLAN.md) for the full roadmap and design decisions.

## Current status

Phase 0 (scaffold), the `!lag` ping game, and the `!average` command are implemented.
The remaining features (rules gate, birthdays, leveling, social) are specced in PLAN.md
but not built yet.

## Requirements

- Python 3.10+ (3.11 recommended)
- A Fluxer account and a bot application (for the token)
- Docker (optional, for containerized deployment)

## Setup

1. **Create the bot** in the Fluxer developer portal and copy its token.
2. **Enable the privileged intents** for the bot: `MESSAGE_CONTENT` (required to read
   commands) and `GUILD_MEMBERS` (required for join/welcome events). Without these the
   gateway will reject the connection.
3. **Configure the environment:**
   ```sh
   cp .env.example .env
   # edit .env and set BOT_TOKEN (and PREFIX / GUILD_TIMEZONE if you like)
   ```
4. **Install dependencies:**
   ```sh
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

## Running locally

From the project root:

```sh
python -m app.main
```

Then, in a server the bot is in, try `!lag`.

## Running with Docker

```sh
docker compose up -d --build
docker compose logs -f
```

The SQLite DB is stored in `./data` (mounted into the container), so it persists across
rebuilds.

## Project layout

```
app/
  main.py       # entry point: builds the Bot, loads cogs, runs
  config.py     # env/config loading
  db.py         # SQLite schema + connection
  utils.py      # shared helpers (ping roll, arg parsing)
  scheduler.py  # recurring tasks (placeholder — used from Phase 3 on)
  cogs/         # one module per feature (auto-loaded)
    lag.py      # !lag ping game
    average.py  # !average cheeky verdict
```

## Notes

- This repo vendors a clone of the `fluxer.py` library for reference. The bot itself depends
  on `fluxer.py` from PyPI (see `requirements.txt`).