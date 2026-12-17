#!/bin/sh
set -eu

DATA_DIR="${RAILWAY_VOLUME_MOUNT_PATH:-/data}"
mkdir -p "$DATA_DIR/backups"

# Seed the persistent volume once with the database shipped in this private project.
# Existing volume data is never overwritten on redeploy.
if [ ! -s "$DATA_DIR/data.db" ]; then
  if [ -s /app/data.db ]; then
    cp /app/data.db "$DATA_DIR/data.db"
  else
    touch "$DATA_DIR/data.db"
  fi
fi

export DATABASE_PATH="$DATA_DIR/data.db"
export BACKUP_DIR="$DATA_DIR/backups"
exec opentelemetry-instrument python /app/railway_start.py
