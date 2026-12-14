#!/usr/bin/env bash
# LeadBeast EC2 deploy — pull + rebuild + recreate.
#
# Run ON the EC2 host (as a sudoer). `docker compose restart` won't pick up
# code changes because src/ is COPY'd into the image (no bind mount in
# compose.yaml), so a rebuild is mandatory after every git pull.
#
# From a dev machine:
#   ssh -i ~/.ssh/leadbeast.pem ubuntu@<host> 'sudo bash /opt/leadbeast/deploy/aws/deploy.sh'
set -euo pipefail

REPO=/opt/leadbeast
SERVICES=(app worker)

cd "$REPO"

echo "[1/4] pull"
OLD=$(git rev-parse --short HEAD)
git fetch --quiet origin main
git merge --ff-only origin/main
NEW=$(git rev-parse --short HEAD)
if [ "$OLD" = "$NEW" ]; then
  echo "  already at $NEW — nothing to deploy"
  exit 0
fi
echo "  $OLD -> $NEW"

echo "[2/4] build ${SERVICES[*]}"
docker compose build "${SERVICES[@]}"

echo "[3/4] up -d (recreate on new image)"
docker compose up -d "${SERVICES[@]}"

echo "[4/4] health"
sleep 5
if ! curl -fsS --max-time 10 http://127.0.0.1:8000/health; then
  echo
  echo "!! /health failed — recent app logs:"
  docker compose logs --tail=40 app
  exit 1
fi
echo
echo "deployed $NEW"
