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