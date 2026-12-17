#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Railway entry point: verify config, back up SQLite, then start Telegram polling."""
import os
import threading
import time

import bot
from backup_db import backup_database, prune_backups


def backup_worker():
    interval = max(3600, int(os.environ.get("BACKUP_INTERVAL_SECONDS", "86400")))
    retention = max(2, int(os.environ.get("BACKUP_RETENTION_COUNT", "14")))
    while True:
        time.sleep(interval)
        try:
            path = backup_database(bot.DB_PATH)
            removed = prune_backups(keep=retention)
            print("Scheduled SQLite backup verified: %s (pruned %d)" % (path, removed), flush=True)
        except Exception as exc:
            print("WARNING: scheduled SQLite backup failed: %s" % exc, flush=True)


def main():
    if not bot.TG:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Add it in Railway Variables.")
    os.makedirs(os.environ.get("BACKUP_DIR", "/data/backups"), exist_ok=True)
    retention = max(2, int(os.environ.get("BACKUP_RETENTION_COUNT", "14")))
    initial = backup_database(bot.DB_PATH)
    prune_backups(keep=retention)
    print("Initial SQLite backup verified: %s" % initial, flush=True)
    threading.Thread(target=backup_worker, name="sqlite-backups", daemon=True).start()
    bot.poll()


if __name__ == "__main__":
    main()
