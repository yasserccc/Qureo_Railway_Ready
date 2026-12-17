#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create and verify a consistent SQLite backup of the Qureo bot database."""

import argparse
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = Path(os.environ.get("DATABASE_PATH", str(ROOT / "data.db"))).resolve()
DEFAULT_DIR = Path(os.environ.get("BACKUP_DIR", str(ROOT / "backups"))).resolve()


def backup_database(source_path=DEFAULT_DB, destination_path=None):
    source_path = Path(source_path).resolve()
    if not source_path.is_file():
        raise FileNotFoundError("Database file not found: %s" % source_path)

    if destination_path is None:
        DEFAULT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        destination_path = DEFAULT_DIR / ("data-%s.sqlite3" % stamp)
    else:
        destination_path = Path(destination_path).resolve()
        destination_path.parent.mkdir(parents=True, exist_ok=True)

    if source_path == destination_path:
        raise ValueError("Backup destination must differ from the source database")
    if destination_path.exists():
        raise FileExistsError("Backup destination already exists: %s" % destination_path)

    source = sqlite3.connect(str(source_path), timeout=30)
    target = None
    try:
        # VACUUM INTO avoids Connection.backup(), which rejects wrapped connections
        source.execute("VACUUM INTO ?", (str(destination_path),))
        target = sqlite3.connect(str(destination_path), timeout=30)
        check = target.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError("Backup integrity check failed: %s" % check)
    except Exception:
        if target is not None:
            target.close()
        source.close()
        try:
            destination_path.unlink()
        except OSError:
            pass
        raise
    else:
        target.close()
        source.close()
    return destination_path


def prune_backups(directory=DEFAULT_DIR, keep=14):
    """Keep the newest `keep` verified SQLite backups; never touch the live DB."""
    directory = Path(directory)
    if not directory.exists():
        return 0
    files = sorted(directory.glob("data-*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[max(0, int(keep)):]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_DB), help="Source SQLite database")
    parser.add_argument("--output", default=None, help="Optional exact backup file path")
    args = parser.parse_args()
    path = backup_database(args.source, args.output)
    removed = prune_backups(keep=int(os.environ.get("BACKUP_RETENTION_COUNT", "14")))
    print("Backup created and verified: %s (old backups removed: %d)" % (path, removed))


if __name__ == "__main__":
    main()
