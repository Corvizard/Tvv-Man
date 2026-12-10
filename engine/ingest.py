"""
ingest.py — Database Reconciliation
=====================================

Takes the output of scanner.scan_media() and reconciles it against the
database. This is a full sync — not an append.

WHAT THIS MEANS:
  - New files on disk → inserted with played=0
  - Files still on disk → untouched (played state preserved)
  - Files no longer on disk → deleted from database
  - Groups/shows with no remaining files → deleted automatically (CASCADE)

WHY RECONCILE INSTEAD OF APPEND:
  The old INSERT OR IGNORE approach was safe but left ghost rows whenever
  files were moved or deleted. Ghost rows cause probe errors mid-broadcast
  and pollute the intermission/episode pools with paths that don't exist.

  Reconciling against disk on every scan keeps the database honest.
  The only state we preserve is played=True for files that still exist —
  everything else reflects current reality on disk.

IDENTITY:
  Path is the stable identity for files. If a file moves, its old path
  is deleted and its new path is inserted (played=0). We can't distinguish
  a move from a delete+add, and we don't need to — both are handled correctly.

  Shows and intermission groups are identified by name (directory name).
  Renaming a show directory looks like deleting the old show and adding a
  new one. Episode played state resets, which is correct and honest.
"""

import sqlite3
import os
import logging

logger = logging.getLogger(__name__)


def ingest_scan_results(scan_result: dict, db_path: str):
    """
    Reconcile scanned media against the database.

    Args:
        scan_result: Output from scanner.scan_media()
        db_path:     Path to the SQLite database file
    """
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    c = conn.cursor()

    try:
        _reconcile_shows(c, scan_result["shows"])
        _reconcile_intermissions(c, scan_result["intermissions"])
        conn.commit()

        show_count    = len(scan_result["shows"])
        episode_count = sum(len(eps) for eps in scan_result["shows"].values())
        inter_count   = len(scan_result["intermissions"])
        logger.info(
            f"Ingest complete: {show_count} shows, "
            f"{episode_count} episodes, {inter_count} intermissions"
        )

    except Exception as e:
        logger.error(f"Ingest failed: {e}", exc_info=True)
        conn.rollback()
        raise

    finally:
        conn.close()


# =============================================================================
# SHOWS
# =============================================================================

def rebase_media_paths(db_path: str, media_root):
    """
    Keep played history when the media library's location changes.

    Files are identified by their full path. If the library moves (a new
    drive letter or mount point, or switching between Docker's /media and
    the real folder), every stored path stops matching, and the reconcile
    below would delete every row and re-add it as unplayed.

    To prevent that, work out where the library USED to be from one stored
    episode (its path always ends in "<show folder>/<file name>") and
    rewrite that prefix to the current media root, before reconciling.
    """
    import re
    from pathlib import Path

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("""
            SELECT e.path, s.title, e.episode_title
            FROM episodes e JOIN shows s ON s.id = e.show_id
            WHERE substr(e.path, -length(e.episode_title)) = e.episode_title    -- not a shortcut: its path ends in its own name
            LIMIT 1
        """).fetchone()
        if not row:
            return
        path, show_title, episode_title = row
        parts = re.split(r"[/\\]", path)
        if parts[-2:] != [show_title, episode_title]:
            return  # Not the layout we expect — leave it to the reconcile.
        old_root = path[:len(path) - len(show_title) - len(episode_title) - 2]
        new_root = Path(media_root)
        if not old_root or Path(old_root) == new_root:
            return

        moved = 0
        for table in ("episodes", "intermissions"):
            rows = conn.execute(f"SELECT id, path FROM {table}").fetchall()
            for row_id, old_path in rows:
                if not old_path.startswith(old_root):
                    continue
                relative = [p for p in re.split(r"[/\\]", old_path[len(old_root):]) if p]
                conn.execute(f"UPDATE {table} SET path = ? WHERE id = ?",
                             (str(new_root.joinpath(*relative)), row_id))
                moved += 1
        conn.commit()
        logger.info(f"Media library moved: {old_root} -> {new_root} "
                    f"({moved} paths updated, played history kept)")
    except sqlite3.Error as e:
        logger.warning(f"Could not rebase media paths: {e}")
        conn.rollback()
    finally:
        conn.close()


def _forget_interrupted(c, column: str, ids_query: str, value):
    """
    A file about to leave the library may be the one the channel was
    interrupted on (playback_state points at it, to resume there). Drop that
    pointer first: the database refuses to delete a row something points at,
    and there is nothing left to resume.
    """
    c.execute(f"""UPDATE playback_state SET {column} = NULL, playback_offset = 0, started_at = NULL
                  WHERE {column} IN ({ids_query})""", (value,))


def _reconcile_shows(c, shows_on_disk: dict):
    """
    Sync shows and episodes tables against what's currently on disk.

    Shows are identified by title (directory name).
    Episodes are identified by path.
    """
    # -------------------------------------------------------------------------
    # SHOWS: remove any show not present on disk
    # -------------------------------------------------------------------------
    titles_on_disk = set(shows_on_disk.keys())

    c.execute("SELECT id, title FROM shows")
    db_shows = {title: sid for sid, title in c.fetchall()}

    # Delete shows that no longer exist on disk.
    # ON DELETE CASCADE removes their episodes automatically.
    for title, sid in db_shows.items():
        if title not in titles_on_disk:
            _forget_interrupted(c, "episode_id", "SELECT id FROM episodes WHERE show_id = ?", sid)
            c.execute("DELETE FROM shows WHERE id = ?", (sid,))
            logger.info(f"Removed show no longer on disk: {title}")

    # -------------------------------------------------------------------------
    # EPISODES: for each show on disk, sync its episode list
    # -------------------------------------------------------------------------
    for show_title, episodes_on_disk in shows_on_disk.items():

        # Ensure the show row exists (insert if new, leave played state if existing)
        c.execute(
            "INSERT OR IGNORE INTO shows (title, played) VALUES (?, 0)",
            (show_title,)
        )
        show_id = c.execute(
            "SELECT id FROM shows WHERE title = ?", (show_title,)
        ).fetchone()[0]

        # Build set of paths currently on disk for this show
        paths_on_disk = {ep["path"] for ep in episodes_on_disk}

        # Fetch all episode paths currently in the database for this show
        c.execute("SELECT id, path FROM episodes WHERE show_id = ?", (show_id,))
        db_episodes = {path: eid for eid, path in c.fetchall()}

        # Delete episodes whose paths no longer exist on disk
        for path, eid in db_episodes.items():
            if path not in paths_on_disk:
                _forget_interrupted(c, "episode_id", "SELECT ?", eid)
                c.execute("DELETE FROM episodes WHERE id = ?", (eid,))
                logger.debug(f"Removed episode no longer on disk: {path}")

        # Insert new episodes (paths not yet in the database)
        # New files go in under a placeholder position first. Their real
        # position may already belong to another episode (a file added in the
        # middle of a season shifts everything after it), and two episodes
        # of one show can't hold the same position at once.
        added = 0
        for ep in episodes_on_disk:
            if ep["path"] not in db_episodes:
                added += 1
                c.execute("""
                    INSERT INTO episodes
                        (show_id, episode_index, episode_title, path, played)
                    VALUES (?, ?, ?, ?, 0)
                """, (show_id, -1_000_000 - added, ep["episode_title"], ep["path"]))
                logger.debug(f"Added new episode: {ep['episode_title']}")

        # Make every episode's position match the order on disk. Played
        # marks are untouched — they belong to the episode, not the position —
        # so a sequential show simply carries on with its next unwatched one.
        wanted = {ep["path"]: ep["episode_index"] for ep in episodes_on_disk}
        c.execute("SELECT id, path, episode_index FROM episodes WHERE show_id = ?", (show_id,))
        moves = [(eid, wanted[path]) for eid, path, index in c.fetchall() if wanted.get(path) != index]
        if moves:
            # Two passes, via negative numbers, so no two rows ever collide.
            c.executemany("UPDATE episodes SET episode_index = ? WHERE id = ?",
                          [(-1 - n, eid) for n, (eid, _) in enumerate(moves)])
            c.executemany("UPDATE episodes SET episode_index = ? WHERE id = ?",
                          [(index, eid) for eid, index in moves])
            if len(moves) > added:
                logger.info(f"Re-ordered {len(moves) - added} episode(s) of '{show_title}' to match the order on disk")


# =============================================================================
# INTERMISSIONS
# =============================================================================

def _reconcile_intermissions(c, intermissions_on_disk: list):
    """
    Sync intermission_groups and intermissions tables against what's on disk.

    Groups are identified by (type, name).
    Intermission files are identified by path.
    """
    # -------------------------------------------------------------------------
    # Build a lookup: (type, name) -> [list of file dicts] from disk
    # -------------------------------------------------------------------------
    groups_on_disk = {}
    for inter in intermissions_on_disk:
        key = (inter["tags"]["type"], inter["tags"]["group"])
        groups_on_disk.setdefault(key, []).append(inter)

    # -------------------------------------------------------------------------
    # GROUPS: remove any group not present on disk
    # ON DELETE CASCADE removes their intermission files automatically.
    # -------------------------------------------------------------------------
    c.execute("SELECT id, type, name FROM intermission_groups")
    db_groups = {(itype, name): gid for gid, itype, name in c.fetchall()}

    for (itype, name), gid in db_groups.items():
        if (itype, name) not in groups_on_disk:
            _forget_interrupted(c, "intermission_id", "SELECT id FROM intermissions WHERE group_id = ?", gid)
            c.execute("DELETE FROM intermission_groups WHERE id = ?", (gid,))
            logger.info(f"Removed intermission group no longer on disk: {itype}/{name}")

    # -------------------------------------------------------------------------
    # FILES: for each group on disk, sync its file list
    # -------------------------------------------------------------------------
    for (itype, name), files_on_disk in groups_on_disk.items():

        # Ensure group row exists
        c.execute("""
            INSERT OR IGNORE INTO intermission_groups
                (type, name, played, plays_since_reset)
            VALUES (?, ?, 0, 0)
        """, (itype, name))

        group_id = c.execute("""
            SELECT id FROM intermission_groups WHERE type = ? AND name = ?
        """, (itype, name)).fetchone()[0]

        # Build set of paths currently on disk for this group
        paths_on_disk = {f["path"] for f in files_on_disk}

        # Fetch all file paths currently in the database for this group
        c.execute(
            "SELECT id, path FROM intermissions WHERE group_id = ?", (group_id,)
        )
        db_files = {path: fid for fid, path in c.fetchall()}

        # Delete files whose paths no longer exist on disk
        for path, fid in db_files.items():
            if path not in paths_on_disk:
                _forget_interrupted(c, "intermission_id", "SELECT ?", fid)
                c.execute("DELETE FROM intermissions WHERE id = ?", (fid,))
                logger.debug(f"Removed intermission no longer on disk: {path}")

        # Insert new files (paths not yet in the database)
        for inter in files_on_disk:
            if inter["path"] not in db_files:
                c.execute("""
                    INSERT INTO intermissions
                        (title, path, group_id, played)
                    VALUES (?, ?, ?, 0)
                """, (inter["title"], inter["path"], group_id))
                logger.debug(f"Added new intermission: {inter['title']}")
