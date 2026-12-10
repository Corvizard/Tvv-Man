#!/usr/bin/env python3
"""
test_schedule.py — Schedule Simulation
=======================================

Runs the schedule engine against your actual media library without
encoding or streaming any video. Fast — 100 iterations takes ~2 seconds.

Use this to verify your shows.yaml is working correctly before
committing to a live broadcast.

USAGE:
  python test_schedule.py                     # 10 iterations
  python test_schedule.py -n 50               # 50 iterations
  python test_schedule.py -n 100 --verbose    # show DB state after each step
  python test_schedule.py --fresh -n 20       # start with empty database
  python test_schedule.py --state             # show current DB state and exit

Run it from a channel folder: it reads MEDIA_PATH from that folder's .env.
The console's dry run (Schedule → Dry run) does the same without rescanning.
"""

import sys
import argparse
import sqlite3
import logging
from pathlib import Path

from schedule import ScheduleEngine
from config import config
from init_db import init_db
from scanner import scan_media
from ingest import ingest_scan_results

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logger = logging.getLogger(__name__)


def print_state(schedule: ScheduleEngine):
    """Print where every rotation stands: who can come up next, who is waiting."""
    print("\n" + "=" * 65)
    print("ROTATIONS")
    print("=" * 65)
    report = schedule.rotation_report()
    if not report:
        print("(no step in this schedule chooses between several)")
    for rotation in report:
        steps = ", ".join(str(n) for n in rotation["steps"])
        print(f"\nStep{'s' if len(rotation['steps']) > 1 else ''} {steps}: {rotation['text']}")
        for member in rotation["members"]:
            print(f"   {'○' if member['eligible'] else '✓'} {member['name']:<34} {member['status']}")


def simulate(schedule: ScheduleEngine, iterations: int, verbose: bool, db_path: str):
    print(f"\n{'=' * 65}")
    print(f"SIMULATION — {iterations} iterations")
    print(f"{'=' * 65}\n")

    for i in range(iterations):
        print(f"[{i+1:>3}/{iterations}] ", end="")

        try:
            item = schedule.next_item()
        except Exception as e:
            print(f"ERROR: {e}")
            break

        explain = item["explain"]
        waiting = [f"{c['name']}: {c['status']}" for c in explain["candidates"] if not c["eligible"]]
        print(f"{'📺' if item['type'] == 'episode' else '🎬'}  step {explain['step']}: {explain['chosen']} — {explain['detail']}")
        for skipped in item["skipped_steps"]:
            print(f"          step {skipped['step']} skipped — nothing it could play")
        if waiting:
            print(f"          not available: {'; '.join(waiting)}")
        for note in explain["notes"]:
            print(f"          {note}")

        # Exactly what the broadcaster does: record the turn, then mark it played.
        schedule.confirm_aired(item)
        schedule.mark_played(item)

        if verbose:
            print_state(schedule)


def main():
    parser = argparse.ArgumentParser(
        description="Simulate schedule without playing video"
    )
    parser.add_argument("-n", "--iterations", type=int, default=10,
                        help="Number of iterations (default: 10)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="Show database state after each iteration")
    parser.add_argument("--fresh", action="store_true",
                        help="Delete existing test database and start fresh")
    parser.add_argument("--state", action="store_true",
                        help="Show current database state and exit")
    parser.add_argument("--db", type=str, default="test_staging.db",
                        help="Database path (default: test_staging.db)")
    args = parser.parse_args()

    db_path = args.db

    if args.fresh and Path(db_path).exists():
        print(f"🗑  Deleting existing database: {db_path}")
        Path(db_path).unlink()

    print(f"📊 Initializing database: {db_path}")
    init_db(db_path)

    # Detect environment and find media path
    # Read MEDIA_PATH from the channel's .env
    media_root = None
    env_file   = Path(".env")
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("MEDIA_PATH="):
                raw        = line.split("=", 1)[1].strip().strip('"').strip("'")
                candidate  = Path(raw)
                if candidate.exists():
                    media_root = candidate
                    print(f"📁 Using MEDIA_PATH from .env: {media_root}")
                break

    if not media_root:
        print("❌ Could not find media directory.")
        print("   Run this from a channel folder whose .env has MEDIA_PATH.")
        sys.exit(1)

    scan_result = scan_media(media_root, config.INTERMISSION_DIR)
    show_count    = len(scan_result["shows"])
    episode_count = sum(len(eps) for eps in scan_result["shows"].values())
    inter_count   = len(scan_result["intermissions"])
    print(f"🔍 Scanned: {show_count} shows, {episode_count} episodes, {inter_count} intermissions")

    ingest_scan_results(scan_result, db_path)

    schedule = ScheduleEngine(yaml_path="shows.yaml", db_path=db_path)
    print_state(schedule)

    if args.state:
        return

    simulate(schedule, args.iterations, args.verbose, db_path)

    print("\n" + "=" * 65)
    print("FINAL STATE")
    print("=" * 65)
    print_state(schedule)
    print(f"\n✅ Done. Database saved at: {db_path}")
    print(f"   Run with --state to view state without simulating.")


if __name__ == "__main__":
    main()
