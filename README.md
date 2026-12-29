# LAG Bot

A Discord-style bot for the **LAG** server, built on
[fluxer.py](https://github.com/akarealemil/fluxer.py) (a discord.py-style wrapper for the
Fluxer API). It gates the server behind rules acceptance, rolls LAG-themed pings, watches
birthdays, levels up active members (via DM), and more.

See [PLAN.md](PLAN.md) for the full roadmap and design decisions.

## Current status

Phase 0 (scaffold), the `!lag` ping game, the `!average` command, Phase 3
(birthdays), and Phase 4 (leveling) are implemented. Remaining: the rules gate
(Phase 2) and social features — welcome/anniversaries (Phase 5), streaks/
badges (Phase 6). All are specced in PLAN.md.

## Birthdays

Members store their birthday and the bot announces it once a year:

| Command | Who | What |
|---|---|---|
| `!birthday set <MM-DD> [YYYY]` | anyone | Save your birthday (year optional — month/day only is fine) |
| `!birthday view [@user]` | anyone | Show your birthday or someone else's |
| `!birthday clear` | anyone | Delete your birthday |
| `!birthday channel <#channel\|id>` | `MANAGE_GUILD` | Set the announcement channel |

Announcements go to the configured channel (with a mention) **and** a DM to
the person, on the first scheduler pass at/after `BIRTHDAY_ANNOUNCE_HOUR`
local time (default 09:00 in `GUILD_TIMEZONE`). Each birthday is announced
once per year. Feb 29 birthdays are celebrated on Feb 28 in non-leap years.

## Leveling

Chatting earns XP; levels are bragging rights only (no role perks):

| Command | What |
|---|---|
| `!rank [@user]` | Your level, rank, XP progress bar, and message count |
| `!leaderboard` | Top 10 chatters in the server |

- Every non-bot, non-command message in a server counts toward your message
  total; XP (15–25 per message) is awarded at most once per
  `XP_COOLDOWN_SECONDS` (default 60).
- Level curve: `level = floor(sqrt(xp / 100))` — level 1 at 100 XP, level 2
  at 400, level 3 at 900, and so on.
- Leveling up sends a **DM** (skipped silently if your DMs are closed).
- Each server has its own leaderboard; XP is stored per user per guild.

## Bot permissions (OAuth2 invite)

The bot needs these guild permissions (combined integer: `2251800082205760`):

| Permission | Why |
|---|---|
| `MANAGE_ROLES` | Create the Member role, assign/revoke it, set channel overwrites |
| `VIEW_CHANNEL` | Stay visible after the gate denies `@everyone`; required to grant it to Member |
| `SEND_MESSAGES` | Replies, rolls, welcome/birthday/level-up posts |
| `READ_MESSAGE_HISTORY` | Fetch the rules message, read channel context |
| `EMBED_LINKS` | Embeds for welcome/level-up/birthday posts |
| `ADD_REACTIONS` | Drop the ✅ prompt on the rules message |
| `PIN_MESSAGES` | Pin the rules message |

Invite URL (replace `YOUR_CLIENT_ID` and the domain if self-hosted):

```
https://fluxer.app/oauth2/authorize?client_id=YOUR_CLIENT_ID&scope=bot&permissions=2251800082205760
```

Notes:

- Intents (`MESSAGE_CONTENT`, `GUILD_MEMBERS`) are enabled in the developer portal, not
  in the invite link — see Setup step 2 below.
- Fluxer gives the bot a role at position 1 on join, and roles it creates land at position 1
  too. If role assignment fails with a hierarchy error, drag the bot's role above **Member**
  in the community's role settings.
- No `ADMINISTRATOR` / `MANAGE_CHANNELS`: the overwrite endpoint only needs `MANAGE_ROLES`.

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

### Custom (self-hosted) instance

By default the bot talks to the hosted instance (`https://api.fluxer.app/v1`).
To point it at a self-hosted instance, set `FLUXER_API_URL` in `.env` to that
instance's public API base URL **including the `/v1` version path**:

```sh
FLUXER_API_URL=https://api.myinstance.com/v1
```

The exact URL is published by every instance at
`https://<your-instance>/.well-known/fluxer` under `endpoints.api_public`
(no auth needed). The gateway address is discovered from this base, so this
one setting switches both REST and WebSocket traffic — nothing else needs to
change. Leave it empty to stay on the hosted instance. Note that bot tokens
are not interchangeable between instances.

Optional gateway/presence overrides:

```sh
# Skip gateway discovery and connect here instead (e.g. if discovery
# returns an address the bot cannot reach).
GATEWAY_URL=wss://chat.lags.gg/gateway

# Presence (0/1). fluxer.py never sends presence automatically, so presence
# is always effectively off; the flag is accepted for parity.
GATEWAY_PRESENCE_ENABLED=0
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
  scheduler.py  # recurring tasks (birthday announcements)
  cogs/         # one module per feature (auto-loaded)
    lag.py      # !lag ping game
    average.py  # !average cheeky verdict
    birthday.py # !birthday set/view/clear/channel
    levels.py   # XP tracking, !rank, !leaderboard, level-up DMs
```

## Notes

- This repo vendors a clone of the `fluxer.py` library for reference. The bot itself depends
  on `fluxer.py` from PyPI (see `requirements.txt`).