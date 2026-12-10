#!/usr/bin/env python3
"""
mark_played.py — Mass Mark/Unmark Tool
=======================================

Utility for bulk marking shows and episodes as played or unplayed.

USAGE:
  # Mark entire show as played (show state only, episodes unchanged)
  python mark_played.py --show "Show_One" --played

  # Mark entire show as unplayed (show state only, episodes unchanged)
  python mark_played.py --show "Show_One" --unplayed

  # Mark specific episode as played
  python mark_played.py --show "Show_One" --episode 5 --played

  # Mark episode range as played (e.g., episodes 0-49)
  python mark_played.py --show "Show_One" --episode-range 0-49 --played

  # Mark episode range as unplayed (e.g., reset episodes 1-78)
  python mark_played.py --show "Show_Four" --episode-range 1-78 --unplayed

  # Mark ALL episodes in a show as played
  python mark_played.py --show "Show_One" --all-episodes-in-show --played

  # Mark all shows as unplayed (full reset)
  python mark_played.py --all-shows --unplayed

  # Mark all episodes in all shows as unplayed
  python mark_played.py --all-episodes --unplayed

  # Mark specific intermission group as unplayed
  python mark_played.py --intermission "short/anime" --unplayed

  # View current state
  python mark_played.py --status

FOR A CHANNEL (with the channel stopped):
  python mark_played.py --db <channel folder>/data/broadcaster/staging.db --status

NOTES:
  - Show played state and episode played states are independent
  - The scheduler auto-resets episodes when ALL are played and show is selected
  - Episode indices are 0-based (first episode is 0, not 1)

The database is --db, else DB_PATH from the environment, else /data/staging.db.
The console's History panel does the same things for a running channel.
"""

import sqlite3
import argparse
import os
import sys
from pathlib import Path


def get_db_path():
    """Get database path from environment or default."""
    return os.getenv("DB_PATH", "/data/staging.db")


def print_status(db_path: str):
    """Print current played status for all shows and intermissions."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    print("\n" + "=" * 70)
    print("SHOWS STATUS")
    print("=" * 70)

    c.execute("""
        SELECT s.title,
               COUNT(e.id) as total_episodes,
               COALESCE(SUM(CASE WHEN e.played = 1 THEN 1 ELSE 0 END), 0) as played_episodes,
               s.played as show_marked_played
        FROM shows s
        LEFT JOIN episodes e ON e.show_id = s.id
        GROUP BY s.id
        ORDER BY s.title
    """)

    for show_title, total, played, show_marked in c.fetchall():
        status = "✓ PLAYED" if show_marked else "○ UNPLAYED"
        print(f"{show_title:<40} {status:<15} Episodes: {played}/{total}")

    print("\n" + "=" * 70)
    print("INTERMISSION GROUPS STATUS")
    print("=" * 70)

    c.execute("""
        SELECT g.type, g.name,
               COUNT(i.id) as total_files,
               COALESCE(SUM(CASE WHEN i.played = 1 THEN 1 ELSE 0 END), 0) as played_files,
               g.played as group_marked_played
        FROM intermission_groups g
        LEFT JOIN intermissions i ON i.group_id = g.id
        GROUP BY g.id
        ORDER BY g.type, g.name
    """)

    for itype, name, total, played, group_marked in c.fetchall():
        status = "✓ PLAYED" if group_marked else "○ UNPLAYED"
        label = f"{itype}/{name}"
        print(f"{label:<40} {status:<15} Files: {played}/{total}")

    print("=" * 70)
    conn.close()


def mark_show(db_path: str, show_name: str, played: bool):
    """Mark a show's played state (does NOT affect episode states)."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # Find show
    c.execute("SELECT id, title FROM shows WHERE LOWER(title) = LOWER(?)", (show_name,))
    row = c.fetchone()

    if not row:
        print(f"❌ Show '{show_name}' not found in database")
        c.execute("SELECT title FROM shows ORDER BY title")
        print("\nAvailable shows:")
        for (title,) in c.fetchall():
            print(f"  - {title}")
        conn.close()
        return False

    show_id, show_title = row
    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    # Mark show only (episodes unchanged for independence)
    c.execute("UPDATE shows SET played = ? WHERE id = ?", (played_val, show_id))

    conn.commit()
    conn.close()

    print(f"✅ Marked show '{show_title}' as {status}")
    print(f"   (Episodes not affected - use --all-episodes-in-show to mark episodes)")
    return True


def mark_episode(db_path: str, show_name: str, episode_index: int, played: bool):
    """Mark a specific episode as played or unplayed."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # Find show
    c.execute("SELECT id, title FROM shows WHERE LOWER(title) = LOWER(?)", (show_name,))
    row = c.fetchone()

    if not row:
        print(f"❌ Show '{show_name}' not found")
        conn.close()
        return False

    show_id, show_title = row

    # Find episode
    c.execute("""
        SELECT id, episode_title FROM episodes
        WHERE show_id = ? AND episode_index = ?
    """, (show_id, episode_index))
    row = c.fetchone()

    if not row:
        print(f"❌ Episode {episode_index} not found in '{show_title}'")
        c.execute("SELECT episode_index, episode_title FROM episodes WHERE show_id = ? ORDER BY episode_index", (show_id,))
        print(f"\nAvailable episodes:")
        for idx, title in c.fetchall():
            print(f"  {idx}: {title}")
        conn.close()
        return False

    episode_id, episode_title = row
    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    c.execute("UPDATE episodes SET played = ? WHERE id = ?", (played_val, episode_id))
    conn.commit()
    conn.close()

    print(f"✅ Marked '{show_title}' episode {episode_index} as {status}")
    print(f"   {episode_title}")
    return True


def mark_episode_range(db_path: str, show_name: str, range_str: str, played: bool):
    """Mark a range of episodes as played or unplayed."""
    # Parse range
    try:
        if '-' not in range_str:
            print(f"❌ Invalid range format. Use 'start-end' (e.g., '0-49')")
            return False

        # Check for malformed input with leading/trailing/double dashes
        if range_str.startswith('-') or range_str.endswith('-') or '--' in range_str:
            print(f"❌ Invalid range format. Contains leading, trailing, or double dashes.")
            print(f"   Use 'start-end' with non-negative integers (e.g., '0-49', '10-78')")
            return False

        parts = range_str.split('-')

        if len(parts) != 2:
            print(f"❌ Invalid range format. Use 'start-end' (e.g., '0-49')")
            return False

        start_idx = int(parts[0])
        end_idx = int(parts[1])

        if start_idx < 0 or end_idx < 0:
            print(f"❌ Episode indices cannot be negative. Use 0 for first episode.")
            return False

        if start_idx > end_idx:
            print(f"❌ Invalid range: start ({start_idx}) must be <= end ({end_idx})")
            return False

    except ValueError as e:
        print(f"❌ Invalid range format. Both values must be non-negative integers")
        return False
        print(f"❌ Invalid range format. Both values must be integers")
        return False

    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # Find show
    c.execute("SELECT id, title FROM shows WHERE LOWER(title) = LOWER(?)", (show_name,))
    row = c.fetchone()

    if not row:
        print(f"❌ Show '{show_name}' not found")
        conn.close()
        return False

    show_id, show_title = row
    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    # Check how many episodes exist in this range
    c.execute("""
        SELECT COUNT(*) FROM episodes
        WHERE show_id = ? AND episode_index >= ? AND episode_index <= ?
    """, (show_id, start_idx, end_idx))
    count = c.fetchone()[0]

    if count == 0:
        print(f"❌ No episodes found in range {start_idx}-{end_idx} for '{show_title}'")
        c.execute("SELECT MIN(episode_index), MAX(episode_index) FROM episodes WHERE show_id = ?", (show_id,))
        min_idx, max_idx = c.fetchone()
        if min_idx is not None:
            print(f"   Available range: {min_idx}-{max_idx}")
        conn.close()
        return False

    # Mark the range
    c.execute("""
        UPDATE episodes SET played = ?
        WHERE show_id = ? AND episode_index >= ? AND episode_index <= ?
    """, (played_val, show_id, start_idx, end_idx))

    conn.commit()
    conn.close()

    print(f"✅ Marked '{show_title}' episodes {start_idx}-{end_idx} as {status}")
    print(f"   Updated {count} episodes")
    return True


def mark_all_episodes_in_show(db_path: str, show_name: str, played: bool):
    """Mark all episodes in a specific show as played or unplayed."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # Find show
    c.execute("SELECT id, title FROM shows WHERE LOWER(title) = LOWER(?)", (show_name,))
    row = c.fetchone()

    if not row:
        print(f"❌ Show '{show_name}' not found")
        conn.close()
        return False

    show_id, show_title = row
    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    # Mark all episodes
    c.execute("UPDATE episodes SET played = ? WHERE show_id = ?", (played_val, show_id))

    c.execute("SELECT COUNT(*) FROM episodes WHERE show_id = ?", (show_id,))
    episode_count = c.fetchone()[0]

    conn.commit()
    conn.close()

    print(f"✅ Marked all episodes in '{show_title}' as {status}")
    print(f"   Updated {episode_count} episodes")
    return True


def mark_all_shows(db_path: str, played: bool):
    """Mark all shows and all their episodes as played or unplayed."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    c.execute("SELECT COUNT(*) FROM shows")
    show_count = c.fetchone()[0]

    c.execute("SELECT COUNT(*) FROM episodes")
    episode_count = c.fetchone()[0]

    # Update shows
    c.execute("UPDATE shows SET played = ?", (played_val,))

    # Update all episodes to match
    c.execute("UPDATE episodes SET played = ?", (played_val,))

    conn.commit()
    conn.close()

    print(f"✅ Marked all {show_count} shows as {status}")
    print(f"   Also updated {episode_count} episodes")
    return True


def mark_all_episodes(db_path: str, played: bool):
    """Mark all episodes in all shows as played or unplayed."""
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    c.execute("SELECT COUNT(*) FROM episodes")
    episode_count = c.fetchone()[0]

    c.execute("UPDATE episodes SET played = ?", (played_val,))
    conn.commit()
    conn.close()

    print(f"✅ Marked all {episode_count} episodes as {status}")
    return True


def mark_intermission_group(db_path: str, group_path: str, played: bool):
    """Mark an intermission group and all its files as played or unplayed."""
    parts = group_path.split("/")
    if len(parts) != 2:
        print(f"❌ Intermission group must be in format 'type/name' (e.g., 'short/anime')")
        return False

    itype, name = parts
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    # Find group
    c.execute("""
        SELECT id FROM intermission_groups
        WHERE LOWER(type) = LOWER(?) AND LOWER(name) = LOWER(?)
    """, (itype, name))
    row = c.fetchone()

    if not row:
        print(f"❌ Intermission group '{group_path}' not found")
        c.execute("SELECT type, name FROM intermission_groups ORDER BY type, name")
        print("\nAvailable groups:")
        for t, n in c.fetchall():
            print(f"  - {t}/{n}")
        conn.close()
        return False

    group_id = row[0]
    played_val = 1 if played else 0
    status = "PLAYED" if played else "UNPLAYED"

    # Mark group
    c.execute("UPDATE intermission_groups SET played = ? WHERE id = ?", (played_val, group_id))

    # Mark all files in group
    c.execute("UPDATE intermissions SET played = ? WHERE group_id = ?", (played_val, group_id))

    c.execute("SELECT COUNT(*) FROM intermissions WHERE group_id = ?", (group_id,))
    file_count = c.fetchone()[0]

    conn.commit()
    conn.close()

    print(f"✅ Marked '{group_path}' as {status}")
    print(f"   Updated {file_count} files")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Mass mark/unmark shows and episodes as played",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )

    # Target selection
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--show", help="Show name to mark")
    target.add_argument("--all-shows", action="store_true", help="Mark all shows")
    target.add_argument("--all-episodes", action="store_true", help="Mark all episodes")
    target.add_argument("--intermission", help="Intermission group (type/name)")
    target.add_argument("--status", action="store_true", help="Show current status")

    # Episode selection (only with --show)
    parser.add_argument("--episode", type=int, help="Specific episode index (0-based)")
    parser.add_argument("--episode-range", help="Episode range (e.g., '0-49' or '10-78')")
    parser.add_argument("--all-episodes-in-show", action="store_true",
                       help="Mark all episodes in the specified show")

    # Action selection
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--played", action="store_true", help="Mark as played")
    action.add_argument("--unplayed", action="store_true", help="Mark as unplayed")

    # Database override
    parser.add_argument("--db", help="Database path (default: from env or /data/staging.db)")

    args = parser.parse_args()

    # Get database path
    db_path = args.db if args.db else get_db_path()

    if not Path(db_path).exists():
        print(f"❌ Database not found: {db_path}")
        print("\nA channel's database is <channel folder>/data/broadcaster/staging.db:")
        print("specify it with --db /path/to/staging.db")
        return 1

    # Status command doesn't need played/unplayed
    if args.status:
        print_status(db_path)
        return 0

    # All other commands need --played or --unplayed
    if not args.played and not args.unplayed:
        print("❌ Must specify --played or --unplayed")
        return 1

    played = args.played

    # Execute command
    if args.show:
        if args.episode is not None:
            success = mark_episode(db_path, args.show, args.episode, played)
        elif args.episode_range:
            success = mark_episode_range(db_path, args.show, args.episode_range, played)
        elif args.all_episodes_in_show:
            success = mark_all_episodes_in_show(db_path, args.show, played)
        else:
            success = mark_show(db_path, args.show, played)
    elif args.all_shows:
        success = mark_all_shows(db_path, played)
    elif args.all_episodes:
        success = mark_all_episodes(db_path, played)
    elif args.intermission:
        success = mark_intermission_group(db_path, args.intermission, played)
    else:
        print("❌ Invalid command")
        return 1

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
