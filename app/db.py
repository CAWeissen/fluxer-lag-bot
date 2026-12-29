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
    guild_id            TEXT PRIMARY KEY,
    prefix              TEXT NOT NULL DEFAULT '!',
    rules_channel_id    TEXT,
    member_role_id      TEXT,
    birthday_channel_id TEXT,
    welcome_channel_id  TEXT,
    timezone            TEXT NOT NULL DEFAULT 'UTC'
);

-- Membership / verification state
CREATE TABLE IF NOT EXISTS members (
    guild_id    TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    joined_at   TEXT,
    verified_at TEXT,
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

-- Earned badges / achievements (definitions live in code, not a table)
CREATE TABLE IF NOT EXISTS achievements (
    user_id        TEXT NOT NULL,
    guild_id       TEXT NOT NULL,
    achievement_id TEXT NOT NULL,
    earned_at      TEXT NOT NULL,
    PRIMARY KEY (user_id, guild_id, achievement_id)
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
    """Create any missing tables. Safe to call on every startup."""
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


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
        "welcome_channel_id",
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
) -> None:
    """Upsert the full xp state for one user+guild.

    The caller computes the new totals (see the levels cog); this just
    persists them. All fields are written explicitly so a row is never
    partially updated.
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO xp (user_id, guild_id, xp, level, messages, last_xp_gain_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET
                xp = excluded.xp,
                level = excluded.level,
                messages = excluded.messages,
                last_xp_gain_at = excluded.last_xp_gain_at
            """,
            (str(user_id), str(guild_id), xp, level, messages, last_xp_gain_at),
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