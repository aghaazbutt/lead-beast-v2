#!/bin/bash
# LeadBeast nightly backup — pg_dump + tar of /data + rotation.
#
# Usage: bash deploy/backup.sh [--keep=7]
# Expects LB_DATABASE_URL in /opt/leadbeast/.env (loaded into the compose
# postgres container; we dump via docker compose exec so we don't need
# psql installed on the host).

set -euo pipefail

cd /opt/leadbeast

BACKUP_ROOT="/opt/leadbeast/backups"
KEEP_DAYS="${KEEP_DAYS:-7}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_ROOT"

echo "[backup] start $STAMP"

# 1. Postgres dump (custom format so pg_restore -j works)
DUMP="$BACKUP_ROOT/db-$STAMP.dump"
sudo docker compose exec -T postgres pg_dump -U lb -d lb -Fc --no-owner --no-privileges \
  > "$DUMP"
echo "[backup] db -> $(du -h "$DUMP" | cut -f1)"

# 2. Tar of any uploaded files / volumes we care about
TAR="$BACKUP_ROOT/files-$STAMP.tar.gz"
tar czf "$TAR" --exclude='backups/*' --exclude='__pycache__' --exclude='.git/*' \
  packs/ deploy/ .env 2>/dev/null || true
echo "[backup] files -> $(du -h "$TAR" 2>/dev/null | cut -f1 || echo '—')"

# 3. Rotate: delete files older than KEEP_DAYS
find "$BACKUP_ROOT" -type f -mtime "+${KEEP_DAYS}" -delete
echo "[backup] kept last ${KEEP_DAYS} days in $BACKUP_ROOT"

# 4. If rclone + LB_BACKUP_REMOTE are configured, mirror to object storage
if command -v rclone >/dev/null 2>&1 && [ -n "${LB_BACKUP_REMOTE:-}" ]; then
  rclone copy "$BACKUP_ROOT" "$LB_BACKUP_REMOTE" --quiet
  echo "[backup] mirrored to $LB_BACKUP_REMOTE"
fi

echo "[backup] done $STAMP"
