"""
init_db.py — Database Schema
=============================

Creates the SQLite database tables on first run.
Safe to run multiple times — all tables use CREATE IF NOT EXISTS.

DESIGN PRINCIPLE:
  The database stores RUNTIME STATE only:
    - Which shows/episodes/intermissions exist (discovered by scanner)
    - Which have been played (tracked by schedule engine)
    - What's currently playing (crash recovery)

  Configuration (reset rules, track selection, schedule order)
  lives in shows.yaml, NOT here. This keeps the DB simple and
  makes it easy to reset state without touching configuration.

TABLES:
  shows               — one row per show directory discovered on disk
  episodes            — one row per video file inside a show directory
  intermission_groups — one row per type/group combination (e.g. short/anime)
  intermissions       — one row per intermission video file
  playback_state      — single row, tracks what's currently playing for crash recovery
  playback_config     — single row, runtime track overrides (audio/subtitle)
"""

import sqlite3
import logging

logger = logging.getLogger(__name__)


def init_db(db_path: str):
    """
    Initialize all database tables.
    Called at startup in main.py before anything else runs.

    Args:
        db_path: Full path to the SQLite .db file
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    c = conn.cursor()

    # =========================================================================
    # SHOWS
    # =========================================================================
    # One row per show directory found on disk.
    # played=1 means this show has been selected recently (per reset_show_after rules).
    # plays_since_marked counts how many OTHER shows have played since this one
    # was marked — used for numeric reset_show_after thresholds.
    c.execute("""
        CREATE TABLE IF NOT EXISTS shows (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            title                TEXT    UNIQUE NOT NULL,
            played               INTEGER NOT NULL DEFAULT 0,
            plays_since_marked   INTEGER NOT NULL DEFAULT 0
        )
    """)

    # =========================================================================
    # EPISODES
    # =========================================================================
    # One row per video file inside a show directory.
    # episode_index determines sequential playback order (alphabetical by filename).
    # played=1 means this episode has aired since the last reset.
    c.execute("""
        CREATE TABLE IF NOT EXISTS episodes (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            show_id         INTEGER NOT NULL,
            episode_index   INTEGER NOT NULL,
            episode_title   TEXT    NOT NULL,
            path            TEXT    NOT NULL,
            played          INTEGER NOT NULL DEFAULT 0,

            FOREIGN KEY (show_id) REFERENCES shows(id) ON DELETE CASCADE,
            UNIQUE (show_id, episode_index)
        )
    """)

    # =========================================================================
    # INTERMISSION GROUPS
    # =========================================================================
    # One row per type/group combination discovered in the Intermissions directory.
    # Example: type="short", name="anime" → /media/Intermissions/short/anime/
    #
    # played=1 means this group has been selected recently.
    # plays_since_reset counts how many files from this group have aired
    #   since the last episode reset (for numeric reset_episodes_after).
    # plays_since_marked counts how many OTHER groups have played since this
    #   one was marked (for numeric reset_group_after thresholds).
    c.execute("""
        CREATE TABLE IF NOT EXISTS intermission_groups (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            type               TEXT    NOT NULL,
            name               TEXT    NOT NULL,
            played             INTEGER NOT NULL DEFAULT 0,
            plays_since_reset  INTEGER NOT NULL DEFAULT 0,
            plays_since_marked INTEGER NOT NULL DEFAULT 0,

            UNIQUE (type, name)
        )
    """)

    # =========================================================================
    # INTERMISSIONS
    # =========================================================================
    # One row per intermission video file.
    # group_id links back to the intermission_groups row for this file's type/group.
    c.execute("""
        CREATE TABLE IF NOT EXISTS intermissions (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            title     TEXT    NOT NULL,
            path      TEXT    UNIQUE NOT NULL,
            group_id  INTEGER NOT NULL,
            played    INTEGER NOT NULL DEFAULT 0,

            FOREIGN KEY (group_id) REFERENCES intermission_groups(id) ON DELETE CASCADE
        )
    """)

    # =========================================================================
    # PLAYBACK STATE — crash recovery
    # =========================================================================
    # Single row (id=1 always). Updated before and after each file plays.
    # If the broadcaster crashes mid-episode:
    #   started_at is set, finished_at is NULL → crash detected on next startup.
    # Currently used for logging; full crash-resume would use playback_offset.
    c.execute("""
        CREATE TABLE IF NOT EXISTS playback_state (
            id                INTEGER PRIMARY KEY CHECK (id = 1),
            episode_id        INTEGER,
            intermission_id   INTEGER,
            episode_duration  REAL,
            playback_offset   REAL    NOT NULL DEFAULT 0,
            started_at        TEXT,
            finished_at       TEXT,

            FOREIGN KEY (episode_id)      REFERENCES episodes(id),
            FOREIGN KEY (intermission_id) REFERENCES intermissions(id)
        )
    """)
    c.execute("INSERT OR IGNORE INTO playback_state (id) VALUES (1)")

    # =========================================================================
    # PLAYBACK CONFIG — runtime track overrides
    # =========================================================================
    # Single row (id=1 always). Allows overriding audio/subtitle track selection
    # at runtime without editing shows.yaml. Primarily useful for testing.
    # Normal operation uses track settings from shows.yaml, not this table.
    c.execute("""
        CREATE TABLE IF NOT EXISTS playback_config (
            id              INTEGER PRIMARY KEY CHECK (id = 1),
            video_track     INTEGER NOT NULL DEFAULT 0,
            audio_track     INTEGER NOT NULL DEFAULT 0,
            subtitle_track  INTEGER NOT NULL DEFAULT -1,
            seek_offset     REAL    NOT NULL DEFAULT 0
        )
    """)
    c.execute("INSERT OR IGNORE INTO playback_config (id) VALUES (1)")

    # =========================================================================
    # MIGRATIONS
    # =========================================================================
    # Safely add columns that were introduced after initial schema.
    # This lets existing databases upgrade without losing played state.
    _add_column_if_missing(c, "shows", "plays_since_marked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(c, "intermission_groups", "plays_since_marked", "INTEGER NOT NULL DEFAULT 0")

    conn.commit()
    conn.close()
    logger.info("Database initialized")


def _add_column_if_missing(c, table: str, column: str, definition: str):
    """
    Add a column to an existing table if it doesn't already exist.
    Silently does nothing if the column is already there.
    Used for schema migrations on existing databases.
    """
    try:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        logger.info(f"Schema migration: added {table}.{column}")
    except Exception:
        pass  # Column already exists — this is expected on normal startup


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    init_db("staging.db")
    print("✅ Database initialized at staging.db")
