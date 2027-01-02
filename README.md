# LAG Bot

A Discord-style bot for the **LAG** server, built on
[fluxer.py](https://github.com/akarealemil/fluxer.py) (a discord.py-style wrapper for the
Fluxer API). It gates the server behind rules acceptance, rolls LAG-themed pings, watches
birthdays, levels up active members (via DM), and more.

See [PLAN.md](PLAN.md) for the full roadmap and design decisions.

## Current status

Phases 0–13 are implemented, except the deliberately deferred rules gate
(Phase 2): the `!lag` ping game, `!average`, birthdays, leveling, welcome
DMs, join anniversaries, streaks + achievements, `!help`, voice/stream
time tracking (plus voice XP and AFK-channel exclusion), the monthly
leaderboard post, scheduled event posts (server anniversary + year in
review) plus opt-in individual year-in-review DMs (`!wrapped`), dice
commands (`!d4`–`!d100`), and Magic: The Gathering lookups (`!mtg`).
Everything is specced in PLAN.md.

Admin-only subcommands (`!birthday channel`, `!leaderboard channel`,
`!events channel`) are
gated behind `MANAGE_GUILD` and are hidden from everyone else — including
in `!help` and the usage text.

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

Chatting and voice time earn XP; levels are bragging rights only (no role perks):

| Command | What |
|---|---|
| `!rank [@user]` | Your level, rank, XP progress bar, message count, and streak |
| `!achievements [@user]` | Achievements you've unlocked (and their XP rewards) |
| `!leaderboard` | Top 10 chatters in the server |
| `!leaderboard channel <#channel\|id>` | Set the monthly post channel (admin, `MANAGE_GUILD`) |

- Every non-bot, non-command message in a server counts toward your message
  total; XP (15–25 per message) is awarded at most once per
  `XP_COOLDOWN_SECONDS` (default 60).
- **Monthly leaderboard:** posted automatically to the configured channel at
  **noon on the 1st of each month** (`GUILD_TIMEZONE`), once per month. Admins
  set the channel with `!leaderboard channel`; a failed post is retried
  automatically.
- **Voice XP:** `VOICE_XP_PER_MINUTE` (default 1) XP per full minute of voice
  time, banked when a voice session ends (disconnect or move) — so members who
  mainly hang out in voice keep pace with chatters. Time in the AFK channel
  (`AFK_CHANNEL_ID`) never counts; see [Voice activity](#voice-activity).
- Level curve: `level = floor(sqrt(xp / 50))` — level 1 at 50 XP, level 2
  at 200, level 3 at 450, and so on.
- Leveling up sends a **DM** (skipped silently if your DMs are closed).
- **Streaks:** chatting on consecutive days (guild timezone) builds a daily
  streak. Missing exactly one day is forgiven (the streak survives but doesn't
  grow); missing two or more resets it. Your best streak is kept forever.
- **Achievements:** 43 milestones (Night Owl, Early Bird, level/message/
  streak/voice/streaming tiers, OG, Return of the King). Each unlock sends a
  DM and awards XP — Night Owl / Early Bird give a flat +100, the rest give a
  level-scaled bonus.
- Each server has its own leaderboard; XP is stored per user per guild.

## Dice

Roleplaying dice — one command per die shape, each a uniform roll from 1 to
the number of sides:

| Command | What |
|---|---|
| `!d4` `!d6` `!d8` `!d10` `!d12` `!d20` `!d100` | Roll that die (e.g. `!d20` → 🎲 **d20:** 17) |
| `!statroll` | Roll 1–20 for all six D&D stats: STR, DEX, CON, INT, WIS, CHA |

## Magic: The Gathering

Card lookups powered by [Scryfall](https://scryfall.com/docs/api) (free, no
API key). One command, four subcommands:

| Command | What |
|---|---|
| `!mtg card <name>` | Card embed: image, oracle text, type, set, artist, prices, format legality |
| `!mtg art <name> [border\|card]` | Artwork crop (default), framed art (`border`), or full card (`card`) |
| `!mtg price <name>` | Current market prices (USD, foil, EUR, TIX) |
| `!mtg rulings <name>` | Official rulings for a card, newest first |

Card names are matched exactly first, then fuzzily (`!mtg card lighbning
bolt` still finds Lightning Bolt). Lookups are cached in memory for 10
minutes to stay within Scryfall's rate limits.

## Help

| Command | What |
|---|---|
| `!help` | Lists every available command, grouped by feature |

## Voice activity

No setup needed — the bot watches voice channels passively (it never joins
voice, so no audio dependencies):

- **Voice time:** a session is recorded per user from connect to disconnect;
  moving channels rolls the session over. Streaming time is tracked as a
  nested sub-session while you're live (a subset of voice time).
- **Voice XP:** each full minute of voice time earns
  `VOICE_XP_PER_MINUTE` XP (default 1), banked when the session ends. A
  sub-minute session earns nothing; stream sub-sessions never award XP on
  their own (that time is already in the parent voice session).
- **AFK exclusion:** set `AFK_CHANNEL_ID` to your AFK voice channel and time
  spent there earns nothing — no XP and no achievement progress. Sessions
  aren't even recorded there; moving out of a normal channel into AFK still
  banks the XP for the normal part.
- Voice and streaming time each unlock a 10-tier achievement ladder
  (Mic Check → Voice of LAG; Newcomer → Phenomenon), checked when your voice
  session ends (disconnect, move, or stream toggle) and on each message.
  See `!achievements`.
- Sessions survive restarts: anything left open by a previous run is closed
  at startup — with its voice XP banked — so downtime never counts as voice
  time.

## Welcome & anniversaries

No commands — these happen automatically:

- **Welcome:** when someone joins, the bot DMs them a greeting (template
  configurable via `WELCOME_TEMPLATE` with `{member}` / `{server}`
  placeholders). The join date is recorded for anniversaries; a one-time
  backfill on startup fetches join dates for members who joined before the
  bot was added.
- **Anniversary:** on the anniversary of their join date (first one after a
  full year), the bot DMs a celebration — same scheduling window as
  birthdays (`BIRTHDAY_ANNOUNCE_HOUR` in `GUILD_TIMEZONE`), once per year.
  Feb 29 joiners are celebrated on Feb 28 in non-leap years.

## Scheduled events

Two automatic posts to a dedicated announcements channel (admins pick it with
`!events channel <#channel|id>`), both going out at **noon** in
`GUILD_TIMEZONE` on the first scheduler pass of the day, once per year:

| Command | Who | What |
|---|---|---|
| `!events channel <#channel\|id>` | `MANAGE_GUILD` | Set the announcements channel |

- **Server anniversary:** on the founding date (set `SERVER_FOUNDED_AT` as
  `YYYY-MM-DD`), posts "LAG is **N** years old" with the member count, total
  messages, and total voice hours since founding. Leave `SERVER_FOUNDED_AT`
  empty to disable.
- **Year in review:** on Jan 1, recaps the year that just ended — voice hours
  and longest call, messages/XP earned, new members, achievements unlocked,
  reactions given and the top emojis, plus the voice and chat top 3. Chat
  figures come from monthly XP snapshots (taken on the 1st), so the first
  full review needs a year of snapshots; without a baseline the post is
  skipped rather than guessed.

Event posts need the announcements channel to be configured; nothing is sent
or marked until it is, so setting the channel on the day still gets the post.
`EVENT_MESSAGES=0` disables event posts entirely (birthdays, the monthly
leaderboard, and snapshots keep running). Reactions are counted from deploy
onward — nothing can be backfilled.

### Individual year in review (`!wrapped`)

On the same Jan 1 pass, members who ran `!wrapped` (a single toggle — run it
once to opt in, again to opt out) get a **personal review DM** of the year
that just ended: messages/XP/level gain, most-active channel, voice +
streaming hours, longest call, longest streak, achievements unlocked,
reactions given + top emojis, and their most-reacted message.

- **Opt-in only** — nobody is DM'd unless they ask, and there's no
  on-demand view, so nobody can run it "too early" and get a partial year.
- Delivery is per-user and resumable: a failed pass retries only the members
  it didn't reach; DM-closed members are skipped without year-long retries;
  ex-members are never DM'd. Sends are paced politely on top of the
  library's built-in rate-limit handling.
- Streaks here are plain consecutive days (the all-time `!rank` streak has a
  1-day grace), so the two can differ. Message/reaction data starts at
  deploy — the first full DMs go out Jan 1, 2028.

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
  main.py          # entry point: builds the Bot, loads cogs, runs
  config.py        # env/config loading
  db.py            # SQLite schema + connection
  utils.py         # shared helpers (ping roll, arg parsing, XP curve, dates, streaks)
  achievements.py  # achievement registry + award logic (pure, testable)
  mtg.py           # Scryfall API client (cache + error handling)
  scheduler.py     # recurring tasks (birthday + anniversary announcements)
  cogs/            # one module per feature (auto-loaded)
    lag.py         # !lag ping game
    average.py     # !average cheeky verdict
    birthday.py    # !birthday set/view/clear/channel
    dice.py        # roleplaying dice: !d4–!d100, !statroll (D&D stats)
    help.py        # !help command list
    levels.py      # XP tracking, streaks, achievements, !rank/!achievements/!leaderboard
    mtg.py         # !mtg card/art/price/rulings (Scryfall)
    voice.py       # voice/stream session tracking, voice XP, AFK exclusion
    welcome.py     # welcome DMs on join, join-date tracking + backfill
tests/             # dependency-free test suites (run directly or via pytest)
```

## Notes

- This repo vendors a clone of the `fluxer.py` library for reference. The bot itself depends
  on `fluxer.py` from PyPI (see `requirements.txt`).