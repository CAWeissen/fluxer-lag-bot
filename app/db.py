"""SQLite storage layer.

Owns the database connection and schema. Feature-specific queries are added
here as cogs land. The DB file lives on a Docker volume so data survives
container rebuilds.
"""
from __future__ import annotations

import os
import sqlite3

from . import config

# Every table uses IF NOT EXISTS, so init_db() is safe to run on each start.
SCHEMA = """
-- Per-guild configuration
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id                TEXT PRIMARY KEY,
    prefix                  TEXT NOT NULL DEFAULT '!',
    rules_channel_id        TEXT,
    member_role_id          TEXT,
    birthday_channel_id     TEXT,
    leaderboard_channel_id  TEXT,   -- monthly leaderboard post channel
    last_leaderboard_post   TEXT,   -- 'YYYY-MM' already posted (monthly gate)
    announcements_channel_id TEXT,  -- scheduled event posts (anniversary, year in review)
    timezone                TEXT NOT NULL DEFAULT 'UTC'
);

-- Membership / verification state
CREATE TABLE IF NOT EXISTS members (
    guild_id              TEXT NOT NULL,
    user_id               TEXT NOT NULL,
    joined_at             TEXT,
    verified_at           TEXT,
    last_anniversary_year INTEGER,          -- anniversary announced in this year
    PRIMARY KEY (guild_id, user_id)
);

-- Birthdays
CREATE TABLE IF NOT EXISTS birthdays (
    user_id             TEXT PRIMARY KEY,
    month               INTEGER NOT NULL,
    day                 INTEGER NOT NULL,
    year                INTEGER,          -- nullable (privacy: month/day only)
    timezone            TEXT,             -- nullable -> falls back to guild tz
    last_announced_year INTEGER
);

-- XP / levels
CREATE TABLE IF NOT EXISTS xp (
    user_id         TEXT NOT NULL,
    guild_id        TEXT NOT NULL,
    xp              INTEGER NOT NULL DEFAULT 0,
    level           INTEGER NOT NULL DEFAULT 0,
    messages        INTEGER NOT NULL DEFAULT 0,
    last_xp_gain_at TEXT,                 -- cooldown gate
    night_owl_messages INTEGER NOT NULL DEFAULT 0,  -- cumulative msgs sent 00:00-03:59
    early_bird_messages INTEGER NOT NULL DEFAULT 0, -- cumulative msgs sent 04:00-06:59
    PRIMARY KEY (user_id, guild_id)
);

-- Activity streaks
CREATE TABLE IF NOT EXISTS streaks (
    user_id          TEXT NOT NULL,
    guild_id         TEXT NOT NULL,
    current_streak   INTEGER NOT NULL DEFAULT 0,
    longest_streak   INTEGER NOT NULL DEFAULT 0,
    last_active_date TEXT,                -- YYYY-MM-DD (guild tz)
    PRIMARY KEY (user_id, guild_id)
);

-- Earned achievements (definitions live in code, not a table)
CREATE TABLE IF NOT EXISTS achievements (
    user_id        TEXT NOT NULL,
    guild_id       TEXT NOT NULL,
    achievement_id TEXT NOT NULL,
    earned_at      TEXT NOT NULL,
    PRIMARY KEY (user_id, guild_id, achievement_id)
);

-- Voice/stream sessions (durations derived from started/ended at query time;
-- a 'stream' session is a subset of a 'voice' session for the same user)
CREATE TABLE IF NOT EXISTS voice_sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    channel_id   TEXT NOT NULL,
    kind         TEXT NOT NULL,        -- 'voice' | 'stream'
    started_at   TEXT NOT NULL,        -- ISO 8601 UTC
    ended_at     TEXT                  -- NULL while in progress
);
CREATE INDEX IF NOT EXISTS idx_voice_sessions_lookup
    ON voice_sessions (guild_id, user_id, kind);

-- Monthly XP snapshots (taken on the 1st): lets the year in review compute
-- per-year message/XP deltas, since the xp table only stores cumulative totals.
CREATE TABLE IF NOT EXISTS monthly_stats (
    user_id    TEXT NOT NULL,
    guild_id   TEXT NOT NULL,
    year_month TEXT NOT NULL,          -- 'YYYY-MM' the snapshot was taken in
    xp         INTEGER NOT NULL DEFAULT 0,
    level      INTEGER NOT NULL DEFAULT 0,
    messages   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, guild_id, year_month)
);

-- Reactions given per user per guild per year (incremented on REACTION_ADD;
-- never decremented — 'reactions given' is the stat, not current reaction
-- counts). Serves both the server year-in-review (summed across members) and
-- each member's individual wrapped review (per-user).
CREATE TABLE IF NOT EXISTS reaction_givens (
    guild_id     TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    year         INTEGER NOT NULL,     -- guild-local year of the reaction
    emoji_key    TEXT NOT NULL,        -- stable key: 'custom:<id>' or the unicode char
    emoji_display TEXT NOT NULL,       -- last-seen render form
    count        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, year, emoji_key)
);

-- Every eligible message (non-bot, guild, non-command) logged at send time.
-- Powers the individual wrapped reviews: most-active channel, per-year streak
-- days, and the top-message lookup (author + a truncated quote). Starts at
-- deploy; nothing is backfilled.
CREATE TABLE IF NOT EXISTS message_log (
    message_id TEXT PRIMARY KEY,       -- snowflake, unique
    guild_id   TEXT NOT NULL,
    user_id    TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    created_at TEXT NOT NULL,          -- ISO 8601 UTC
    content    TEXT NOT NULL           -- truncated; used as the top-message quote
);
CREATE INDEX IF NOT EXISTS idx_message_log_user
    ON message_log (guild_id, user_id, created_at);

-- Total reaction-adds per message (feeds 'top message of the year'). The
-- author is resolved via message_log at review time; messages that were
-- never logged (e.g. predating the log) simply never surface.
CREATE TABLE IF NOT EXISTS message_reactions (
    guild_id   TEXT NOT NULL,
    message_id TEXT NOT NULL,
    count      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, message_id)
);

-- Individual wrapped review: opt-ins (per member) and per-year delivery
-- markers (so a user is only ever DM'd one review per covered year).
CREATE TABLE IF NOT EXISTS wrapped_optins (
    guild_id TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS wrapped_sent (
    guild_id TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    year     INTEGER NOT NULL,         -- the covered year the DM was for
    PRIMARY KEY (guild_id, user_id, year)
);

-- Once-per-year dedupe for scheduled event posts (anniversary, year in review).
CREATE TABLE IF NOT EXISTS event_announcements (
    guild_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    year     INTEGER NOT NULL,
    PRIMARY KEY (guild_id, event_id, year)
);
"""


def get_connection() -> sqlite3.Connection:
    """Open a connection to the SQLite DB, creating its directory if needed."""
    db_dir = os.path.dirname(config.DATABASE_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create any missing tables and apply column migrations.

    Safe to call on every startup: CREATE TABLE IF NOT EXISTS plus additive
    ALTER TABLEs guarded by a PRAGMA check.
    """
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive schema migrations for tables that already exist in the wild."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(members)")}
    if "last_anniversary_year" not in cols:
        conn.execute("ALTER TABLE members ADD COLUMN last_anniversary_year INTEGER")

    # Time-of-day message counters (achievements: Night Owl / Early Bird).
    xp_cols = {row[1] for row in conn.execute("PRAGMA table_info(xp)")}
    if "night_owl_messages" not in xp_cols:
        conn.execute(
            "ALTER TABLE xp ADD COLUMN night_owl_messages INTEGER NOT NULL DEFAULT 0"
        )
    if "early_bird_messages" not in xp_cols:
        conn.execute(
            "ALTER TABLE xp ADD COLUMN early_bird_messages INTEGER NOT NULL DEFAULT 0"
        )

    # Monthly leaderboard (channel + last-posted month marker).
    gs_cols = {row[1] for row in conn.execute("PRAGMA table_info(guild_settings)")}
    if "leaderboard_channel_id" not in gs_cols:
        conn.execute(
            "ALTER TABLE guild_settings ADD COLUMN leaderboard_channel_id TEXT"
        )
    if "last_leaderboard_post" not in gs_cols:
        conn.execute(
            "ALTER TABLE guild_settings ADD COLUMN last_leaderboard_post TEXT"
        )
    if "announcements_channel_id" not in gs_cols:
        conn.execute(
            "ALTER TABLE guild_settings ADD COLUMN announcements_channel_id TEXT"
        )


# ---------------------------------------------------------------------------
# Guild settings
# ---------------------------------------------------------------------------

# Columns of guild_settings that set_guild_setting() is allowed to write.
# Whitelisted so the column name can never be interpolated into SQL.
GUILD_SETTING_COLUMNS = frozenset(
    {
        "prefix",
        "rules_channel_id",
        "member_role_id",
        "birthday_channel_id",
        "leaderboard_channel_id",
        "last_leaderboard_post",
        "announcements_channel_id",
        "timezone",
    }
)


def get_guild_settings(guild_id: int | str) -> sqlite3.Row | None:
    """Return the guild_settings row for a guild, or None if unconfigured."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM guild_settings WHERE guild_id = ?", (str(guild_id),)
        )
        return cur.fetchone()
    finally:
        conn.close()


def set_guild_setting(guild_id: int | str, column: str, value: str | None) -> None:
    """Create-or-update a single guild_settings column."""
    if column not in GUILD_SETTING_COLUMNS:
        raise ValueError(f"Unknown guild setting column: {column!r}")
    conn = get_connection()
    try:
        conn.execute(
            f"""
            INSERT INTO guild_settings (guild_id, {column}) VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET {column} = excluded.{column}
            """,
            (str(guild_id), value),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Birthdays
# ---------------------------------------------------------------------------


def set_birthday(
    user_id: int | str,
    month: int,
    day: int,
    year: int | None = None,
    timezone: str | None = None,
) -> None:
    """Insert or replace a user's birthday."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO birthdays
                (user_id, month, day, year, timezone, last_announced_year)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (str(user_id), month, day, year, timezone),
        )
        conn.commit()
    finally:
        conn.close()


def get_birthday(user_id: int | str) -> sqlite3.Row | None:
    """Return the birthdays row for a user, or None."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM birthdays WHERE user_id = ?", (str(user_id),)
        )
        return cur.fetchone()
    finally:
        conn.close()


def clear_birthday(user_id: int | str) -> bool:
    """Delete a user's birthday. Returns True if a row was removed."""
    conn = get_connection()
    try:
        cur = conn.execute("DELETE FROM birthdays WHERE user_id = ?", (str(user_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_all_birthdays() -> list[sqlite3.Row]:
    """Return every stored birthday (the table is small; used by the scheduler)."""
    conn = get_connection()
    try:
        cur = conn.execute("SELECT * FROM birthdays")
        return cur.fetchall()
    finally:
        conn.close()


def mark_birthday_announced(user_id: int | str, year: int) -> None:
    """Record that a user's birthday was announced in `year`."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE birthdays SET last_announced_year = ? WHERE user_id = ?",
            (year, str(user_id)),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# XP / levels
# ---------------------------------------------------------------------------


def get_xp(user_id: int | str, guild_id: int | str) -> sqlite3.Row | None:
    """Return the xp row for a user in a guild, or None if untracked."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM xp WHERE user_id = ? AND guild_id = ?",
            (str(user_id), str(guild_id)),
        )
        return cur.fetchone()
    finally:
        conn.close()


def record_xp_message(
    user_id: int | str,
    guild_id: int | str,
    *,
    xp: int,
    level: int,
    messages: int,
    last_xp_gain_at: str | None,
    night_owl_messages: int = 0,
    early_bird_messages: int = 0,
) -> None:
    """Upsert the full xp state for one user+guild.

    The caller computes the new totals (see the levels cog); this just
    persists them. All fields are written explicitly so a row is never
    partially updated — callers must pass the current time-of-day counters
    (read from the existing row and incremented), not leave them at default.
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO xp (user_id, guild_id, xp, level, messages, last_xp_gain_at,
                            night_owl_messages, early_bird_messages)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET
                xp = excluded.xp,
                level = excluded.level,
                messages = excluded.messages,
                last_xp_gain_at = excluded.last_xp_gain_at,
                night_owl_messages = excluded.night_owl_messages,
                early_bird_messages = excluded.early_bird_messages
            """,
            (
                str(user_id), str(guild_id), xp, level, messages, last_xp_gain_at,
                night_owl_messages, early_bird_messages,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_xp_rank(user_id: int | str, guild_id: int | str) -> int | None:
    """1-based leaderboard position of a user in a guild (by level, then XP).

    Returns None if the user has no xp row. Ties (same level+xp) share the
    better (lower) rank number.
    """
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT xp, level FROM xp WHERE user_id = ? AND guild_id = ?
            """,
            (str(user_id), str(guild_id)),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cur = conn.execute(
            """
            SELECT COUNT(*) FROM xp
            WHERE guild_id = ? AND (level > ? OR (level = ? AND xp > ?))
            """,
            (str(guild_id), row["level"], row["level"], row["xp"]),
        )
        return cur.fetchone()[0] + 1
    finally:
        conn.close()


def get_leaderboard(guild_id: int | str, limit: int = 10) -> list[sqlite3.Row]:
    """Top users in a guild by level, then total XP (descending)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT user_id, xp, level, messages FROM xp
            WHERE guild_id = ?
            ORDER BY level DESC, xp DESC
            LIMIT ?
            """,
            (str(guild_id), limit),
        )
        return cur.fetchall()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Streaks
# ---------------------------------------------------------------------------


def get_streak(user_id: int | str, guild_id: int | str) -> sqlite3.Row | None:
    """Return the streaks row for a user in a guild, or None if untracked."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM streaks WHERE user_id = ? AND guild_id = ?",
            (str(user_id), str(guild_id)),
        )
        return cur.fetchone()
    finally:
        conn.close()


def record_streak(
    user_id: int | str,
    guild_id: int | str,
    *,
    current_streak: int,
    longest_streak: int,
    last_active_date: str,
) -> None:
    """Upsert the full streak state for one user+guild.

    `last_active_date` is a YYYY-MM-DD string in the guild timezone. The
    caller computes the new values (see utils.update_streak); this persists.
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO streaks (user_id, guild_id, current_streak, longest_streak,
                                 last_active_date)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET
                current_streak = excluded.current_streak,
                longest_streak = excluded.longest_streak,
                last_active_date = excluded.last_active_date
            """,
            (str(user_id), str(guild_id), current_streak, longest_streak, last_active_date),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Achievements
# ---------------------------------------------------------------------------


def get_earned_achievements(user_id: int | str, guild_id: int | str) -> set[str]:
    """Set of achievement ids a user has earned in a guild."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT achievement_id FROM achievements WHERE user_id = ? AND guild_id = ?",
            (str(user_id), str(guild_id)),
        )
        return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def record_achievement(
    user_id: int | str, guild_id: int | str, achievement_id: str, earned_at: str
) -> bool:
    """Record a newly earned achievement. Returns False if it was already earned."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO achievements (user_id, guild_id, achievement_id, earned_at)
            VALUES (?, ?, ?, ?)
            """,
            (str(user_id), str(guild_id), achievement_id, earned_at),
        )
        inserted = conn.execute("SELECT changes()").fetchone()[0] > 0
        conn.commit()
        return inserted
    finally:
        conn.close()


def get_achievement_history(user_id: int | str, guild_id: int | str) -> list[sqlite3.Row]:
    """All earned achievements for a user in a guild, oldest first."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT achievement_id, earned_at FROM achievements
            WHERE user_id = ? AND guild_id = ?
            ORDER BY earned_at ASC
            """,
            (str(user_id), str(guild_id)),
        )
        return cur.fetchall()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Members / join anniversaries
# ---------------------------------------------------------------------------


def get_member(guild_id: int | str, user_id: int | str) -> sqlite3.Row | None:
    """Return the members row for a user in a guild, or None if untracked."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM members WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        )
        return cur.fetchone()
    finally:
        conn.close()


def record_member_join(guild_id: int | str, user_id: int | str, joined_at: str | None) -> None:
    """Record a member's join (from the gateway event).

    INSERT OR IGNORE: the first known join time wins and is never overwritten.
    `joined_at` may be None if the event lacked it; a later backfill can fill
    it in via upsert_member_join().
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO members (guild_id, user_id, joined_at)
            VALUES (?, ?, ?)
            """,
            (str(guild_id), str(user_id), joined_at),
        )
        conn.commit()
    finally:
        conn.close()


def upsert_member_join(guild_id: int | str, user_id: int | str, joined_at: str) -> None:
    """Backfill a member's join time from the REST API.

    Fills in rows that are missing `joined_at` but never overwrites a join
    time we already recorded from a gateway event.
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO members (guild_id, user_id, joined_at)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                joined_at = COALESCE(members.joined_at, excluded.joined_at)
            """,
            (str(guild_id), str(user_id), joined_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_members_with_joined_at(guild_id: int | str) -> list[sqlite3.Row]:
    """All members of a guild whose join date is known (for anniversaries)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT user_id, joined_at, last_anniversary_year FROM members
            WHERE guild_id = ? AND joined_at IS NOT NULL
            """,
            (str(guild_id),),
        )
        return cur.fetchall()
    finally:
        conn.close()


def mark_anniversary_announced(guild_id: int | str, user_id: int | str, year: int) -> None:
    """Record that a member's anniversary was announced in `year`."""
    conn = get_connection()
    try:
        conn.execute(
            """
            UPDATE members SET last_anniversary_year = ?
            WHERE guild_id = ? AND user_id = ?
            """,
            (year, str(guild_id), str(user_id)),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Voice / streaming sessions
# ---------------------------------------------------------------------------


def get_open_voice_session(
    guild_id: int | str, user_id: int | str, kind: str
) -> sqlite3.Row | None:
    """The user's in-progress session of `kind` ('voice'/'stream'), or None."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT * FROM voice_sessions
            WHERE guild_id = ? AND user_id = ? AND kind = ? AND ended_at IS NULL
            """,
            (str(guild_id), str(user_id), kind),
        )
        return cur.fetchone()
    finally:
        conn.close()


def get_open_voice_sessions(guild_id: int | str) -> list[sqlite3.Row]:
    """All in-progress sessions in a guild (voice + stream), oldest first."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT * FROM voice_sessions
            WHERE guild_id = ? AND ended_at IS NULL
            ORDER BY started_at ASC
            """,
            (str(guild_id),),
        )
        return cur.fetchall()
    finally:
        conn.close()


def open_voice_session(
    guild_id: int | str,
    user_id: int | str,
    channel_id: int | str,
    kind: str,
    started_at: str,
) -> int:
    """Start a session and return its row id."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT INTO voice_sessions (guild_id, user_id, channel_id, kind, started_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(guild_id), str(user_id), str(channel_id), kind, started_at),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def close_voice_session(session_id: int, ended_at: str) -> None:
    """End an in-progress session (no-op if it was already closed)."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE voice_sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
            (ended_at, session_id),
        )
        conn.commit()
    finally:
        conn.close()


def close_orphaned_voice_sessions(ended_at: str) -> list[sqlite3.Row]:
    """Close every in-progress session; returns the rows that were closed.

    Restart recovery (PLAN §5.5): sessions left open by a previous run would
    otherwise never be closed naturally — the user's next leave event would
    count the whole downtime as voice time. Best-effort: they end at startup.
    The rows are returned so the voice cog can award voice XP for the time
    that was genuinely spent before the restart.
    """
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM voice_sessions WHERE ended_at IS NULL"
        ).fetchall()
        conn.execute(
            "UPDATE voice_sessions SET ended_at = ? WHERE ended_at IS NULL",
            (ended_at,),
        )
        conn.commit()
        return rows
    finally:
        conn.close()


def get_voice_sessions(
    guild_id: int | str,
    user_id: int | str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[sqlite3.Row]:
    """Sessions for a guild, oldest first — optionally one user and/or those
    started in [since, until) (ISO 8601; lexicographic compare is safe because
    every timestamp is written in the same UTC format). Includes in-progress
    sessions; callers decide how to measure them (utils.session_seconds)."""
    sql = "SELECT * FROM voice_sessions WHERE guild_id = ?"
    params: list[str] = [str(guild_id)]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(str(user_id))
    if since is not None:
        sql += " AND started_at >= ?"
        params.append(since)
    if until is not None:
        sql += " AND started_at < ?"
        params.append(until)
    sql += " ORDER BY started_at ASC"
    conn = get_connection()
    try:
        cur = conn.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Monthly snapshots, reaction stats, event announcements
# ---------------------------------------------------------------------------


def snapshot_monthly_stats(guild_id: int | str, year_month: str) -> int:
    """Upsert the current xp totals of every user in the guild as a snapshot
    for `year_month` ('YYYY-MM'). Idempotent — re-running within a month just
    refreshes the values. Returns the number of rows written."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT INTO monthly_stats (user_id, guild_id, year_month, xp, level, messages)
            SELECT user_id, guild_id, ?, xp, level, messages FROM xp WHERE guild_id = ?
            ON CONFLICT(user_id, guild_id, year_month) DO UPDATE SET
                xp = excluded.xp, level = excluded.level, messages = excluded.messages
            """,
            (year_month, str(guild_id)),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_monthly_stats(guild_id: int | str, year_month: str) -> list[sqlite3.Row]:
    """Snapshot rows for one guild+month (empty if never snapshotted)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM monthly_stats WHERE guild_id = ? AND year_month = ?",
            (str(guild_id), year_month),
        )
        return cur.fetchall()
    finally:
        conn.close()


def get_latest_snapshot_month(guild_id: int | str) -> str | None:
    """Most recent snapshotted month for a guild ('YYYY-MM'), or None.

    Zero-padded 'YYYY-MM' strings sort lexicographically, so MAX() gives the
    latest month. A guild that has never been snapshotted (or whose xp table
    was empty at every snapshot pass) returns None.
    """
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT MAX(year_month) FROM monthly_stats WHERE guild_id = ?",
            (str(guild_id),),
        )
        return cur.fetchone()[0]
    finally:
        conn.close()


def record_reaction_given(
    guild_id: int | str, user_id: int | str, year: int, emoji_key: str, emoji_display: str
) -> None:
    """Count one reaction given by a user in `year` (guild-local). Counting adds
    only — removals don't decrement ('reactions given' is the stat, not the
    current count on messages)."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO reaction_givens (guild_id, user_id, year, emoji_key, emoji_display, count)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(guild_id, user_id, year, emoji_key) DO UPDATE SET
                count = count + 1,
                emoji_display = excluded.emoji_display
            """,
            (str(guild_id), str(user_id), int(year), emoji_key, emoji_display),
        )
        conn.commit()
    finally:
        conn.close()


def get_guild_year_reactions(guild_id: int | str, year: int) -> list[sqlite3.Row]:
    """Reaction totals for a guild+year summed across members, most-given
    first (ties alphabetical). Feeds the server year-in-review post."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT emoji_key, MAX(emoji_display) AS emoji_display, SUM(count) AS count
            FROM reaction_givens
            WHERE guild_id = ? AND year = ?
            GROUP BY emoji_key
            ORDER BY count DESC, emoji_key ASC
            """,
            (str(guild_id), int(year)),
        )
        return cur.fetchall()
    finally:
        conn.close()


def get_user_year_reactions(guild_id: int | str, user_id: int | str, year: int) -> list[sqlite3.Row]:
    """One user's reactions in `year`, most-given first (ties alphabetical)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT emoji_key, emoji_display, count FROM reaction_givens
            WHERE guild_id = ? AND user_id = ? AND year = ?
            ORDER BY count DESC, emoji_key ASC
            """,
            (str(guild_id), str(user_id), int(year)),
        )
        return cur.fetchall()
    finally:
        conn.close()


# -- Message log (feeds the individual wrapped reviews) -----------------------


def log_message(
    message_id: int | str,
    guild_id: int | str,
    user_id: int | str,
    channel_id: int | str,
    created_at: str,
    content: str,
) -> None:
    """Record one eligible message. INSERT OR IGNORE: snowflake ids are unique,
    so a retried event can't duplicate the row. Content is truncated — it only
    exists as a quote for the top-message line."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO message_log
                (message_id, guild_id, user_id, channel_id, created_at, content)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(message_id),
                str(guild_id),
                str(user_id),
                str(channel_id),
                created_at,
                (content or "")[:300],
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_message_times(
    guild_id: int | str, user_id: int | str, since_iso: str, until_iso: str
) -> list[str]:
    """UTC timestamps of every logged message by the user in [since, until).
    The caller converts to guild-tz dates for streak computation."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT created_at FROM message_log
            WHERE guild_id = ? AND user_id = ? AND created_at >= ? AND created_at < ?
            ORDER BY created_at ASC
            """,
            (str(guild_id), str(user_id), since_iso, until_iso),
        )
        return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def get_top_channel(
    guild_id: int | str, user_id: int | str, since_iso: str, until_iso: str
) -> tuple[str, int] | None:
    """(channel_id, message count) for the user's most-active channel in the
    window (ties broken by channel id), or None if they logged no messages."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT channel_id, COUNT(*) AS n FROM message_log
            WHERE guild_id = ? AND user_id = ? AND created_at >= ? AND created_at < ?
            GROUP BY channel_id
            ORDER BY n DESC, channel_id ASC
            LIMIT 1
            """,
            (str(guild_id), str(user_id), since_iso, until_iso),
        )
        row = cur.fetchone()
        return (row[0], row[1]) if row else None
    finally:
        conn.close()


def record_message_reaction(guild_id: int | str, message_id: int | str) -> None:
    """Count one reaction-add on a message (feeds 'top message of the year')."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO message_reactions (guild_id, message_id, count)
            VALUES (?, ?, 1)
            ON CONFLICT(guild_id, message_id) DO UPDATE SET count = count + 1
            """,
            (str(guild_id), str(message_id)),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_top_message(
    guild_id: int | str, user_id: int | str, since_iso: str, until_iso: str
) -> tuple[str, int] | None:
    """(content quote, reaction count) for the user's most-reacted message in
    the window, or None. Only messages present in message_log can surface."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT m.content, r.count FROM message_reactions r
            JOIN message_log m ON m.message_id = r.message_id
            WHERE r.guild_id = ? AND m.guild_id = ? AND m.user_id = ?
              AND m.created_at >= ? AND m.created_at < ?
            ORDER BY r.count DESC
            LIMIT 1
            """,
            (str(guild_id), str(guild_id), str(user_id), since_iso, until_iso),
        )
        row = cur.fetchone()
        return (row[0], row[1]) if row else None
    finally:
        conn.close()


# -- Wrapped (individual year in review) ---------------------------------------


def is_wrapped_opted_in(guild_id: int | str, user_id: int | str) -> bool:
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT 1 FROM wrapped_optins WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        )
        return cur.fetchone() is not None
    finally:
        conn.close()


def set_wrapped_optin(guild_id: int | str, user_id: int | str, on: bool) -> None:
    """Add or remove the user's opt-in for the individual year-in-review DM."""
    conn = get_connection()
    try:
        if on:
            conn.execute(
                "INSERT OR IGNORE INTO wrapped_optins (guild_id, user_id) VALUES (?, ?)",
                (str(guild_id), str(user_id)),
            )
        else:
            conn.execute(
                "DELETE FROM wrapped_optins WHERE guild_id = ? AND user_id = ?",
                (str(guild_id), str(user_id)),
            )
        conn.commit()
    finally:
        conn.close()


def get_wrapped_optins(guild_id: int | str) -> list[str]:
    """User ids opted in for this guild."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT user_id FROM wrapped_optins WHERE guild_id = ?", (str(guild_id),)
        )
        return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def wrapped_dm_sent(guild_id: int | str, user_id: int | str, year: int) -> bool:
    """Whether the user already received (or was permanently skipped for) the
    `year` wrapped review."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT 1 FROM wrapped_sent WHERE guild_id = ? AND user_id = ? AND year = ?",
            (str(guild_id), str(user_id), int(year)),
        )
        return cur.fetchone() is not None
    finally:
        conn.close()


def mark_wrapped_sent(guild_id: int | str, user_id: int | str, year: int) -> None:
    """Record a wrapped review as delivered/skipped for the user (idempotent)."""
    conn = get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO wrapped_sent (guild_id, user_id, year) VALUES (?, ?, ?)",
            (str(guild_id), str(user_id), int(year)),
        )
        conn.commit()
    finally:
        conn.close()


def get_new_members_between(
    guild_id: int | str, since_iso: str, until_iso: str
) -> list[sqlite3.Row]:
    """Members whose joined_at falls in [since, until) — for the year in
    review. Members with no recorded join date are excluded."""
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            SELECT user_id, joined_at FROM members
            WHERE guild_id = ? AND joined_at >= ? AND joined_at < ?
            ORDER BY joined_at ASC
            """,
            (str(guild_id), since_iso, until_iso),
        )
        return cur.fetchall()
    finally:
        conn.close()


def get_achievements_between(
    guild_id: int | str,
    since_iso: str,
    until_iso: str,
    user_id: int | str | None = None,
) -> list[sqlite3.Row]:
    """Achievement rows earned in [since, until), optionally one user — oldest
    first. Used for the server year-in-review count and per-user wrapped
    reviews (which also show names)."""
    sql = (
        "SELECT user_id, achievement_id FROM achievements "
        "WHERE guild_id = ? AND earned_at >= ? AND earned_at < ?"
    )
    params: list[str] = [str(guild_id), since_iso, until_iso]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(str(user_id))
    sql += " ORDER BY earned_at ASC"
    conn = get_connection()
    try:
        cur = conn.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def count_achievements_between(guild_id: int | str, since_iso: str, until_iso: str) -> int:
    """Achievements earned in [since, until) across the guild."""
    return len(get_achievements_between(guild_id, since_iso, until_iso))


def total_messages(guild_id: int | str) -> int:
    """Sum of all recorded message counts in the guild (cumulative)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT COALESCE(SUM(messages), 0) FROM xp WHERE guild_id = ?",
            (str(guild_id),),
        )
        return cur.fetchone()[0]
    finally:
        conn.close()


def count_members(guild_id: int | str) -> int:
    """Number of tracked members in the guild."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT COUNT(*) FROM members WHERE guild_id = ?", (str(guild_id),)
        )
        return cur.fetchone()[0]
    finally:
        conn.close()


def event_announcement_done(guild_id: int | str, event_id: str, year: int) -> bool:
    """Whether an event was already announced for a guild in `year` (once-per-year gate)."""
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT 1 FROM event_announcements WHERE guild_id = ? AND event_id = ? AND year = ?",
            (str(guild_id), event_id, int(year)),
        )
        return cur.fetchone() is not None
    finally:
        conn.close()


def mark_event_announced(guild_id: int | str, event_id: str, year: int) -> None:
    """Record an event announcement for a guild (idempotent)."""
    conn = get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO event_announcements (guild_id, event_id, year) VALUES (?, ?, ?)",
            (str(guild_id), event_id, int(year)),
        )
        conn.commit()
    finally:
        conn.close()