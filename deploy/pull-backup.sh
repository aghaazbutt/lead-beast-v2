#!/bin/bash
# Pull the latest DB dump + files tarball from EC2 to your laptop.
#
# Usage: bash deploy/pull-backup.sh
#
# What this gives you: if the AWS account is deleted or the EC2 host dies,
# you can restore the DB on a fresh Postgres with:
#   pg_restore -d lb --no-owner --no-privileges --clean --if-exists \
#     backups-local/db-<stamp>.dump
# and the files tarball (packs/, deploy/, .env) with `tar xzf`.

set -euo pipefail

cd "$(dirname "$0")/.."

SSH_KEY="${SSH_KEY:-$HOME/.ssh/leadbeast.pem}"
EC2_HOST="${EC2_HOST:-ubuntu@54.206.108.16}"
LOCAL_DIR="${LOCAL_DIR:-backups-local}"

mkdir -p "$LOCAL_DIR"

echo "[pull] triggering fresh backup on EC2…"
ssh -i "$SSH_KEY" "$EC2_HOST" 'cd /opt/leadbeast && sudo bash deploy/backup.sh' >/dev/null

echo "[pull] syncing to $LOCAL_DIR/"
ssh -i "$SSH_KEY" "$EC2_HOST" 'sudo chmod -R a+r /opt/leadbeast/backups/' >/dev/null
scp -q -i "$SSH_KEY" "$EC2_HOST:/opt/leadbeast/backups/*" "$LOCAL_DIR/"

echo "[pull] local backups:"
ls -lh "$LOCAL_DIR/" | tail -n +2

echo
echo "[pull] total $(du -sh "$LOCAL_DIR/" | cut -f1) in $LOCAL_DIR/"
echo "[pull] done. Restore with:"
echo "  pg_restore -d lb --no-owner --no-privileges --clean --if-exists \\"
echo "    $LOCAL_DIR/db-<stamp>.dump"
