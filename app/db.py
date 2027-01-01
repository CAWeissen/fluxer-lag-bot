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
    timezone            TEXT NOT NULL DEFAULT 'UTC'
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
) -> list[sqlite3.Row]:
    """Sessions for a guild, oldest first — optionally one user and/or those
    started at/after `since` (ISO 8601; lexicographic compare is safe because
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
    sql += " ORDER BY started_at ASC"
    conn = get_connection()
    try:
        cur = conn.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()