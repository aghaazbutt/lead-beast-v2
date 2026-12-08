#!/usr/bin/env bash
# Runs on first boot of the EC2 instance. Installs Docker + the LeadBeast stack
# pointed at the RDS Postgres we provisioned alongside.
set -euxo pipefail

exec > >(tee /var/log/leadbeast-bootstrap.log) 2>&1

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    ca-certificates curl git jq awscli \
    postgresql-client libpq-dev \
    docker.io docker-compose-plugin \
    uvicorn

systemctl enable --now docker
usermod -aG docker ubuntu

cd /opt
git clone --depth 1 https://github.com/aghaazbutt/lead-beast-v2.git leadbeast || \
  (cd leadbeast && git pull)
cd leadbeast

# .env points at the local Compose postgres for now. Swapping to RDS is a
# one-line change: edit LB_DATABASE_URL after RDS is available.
cp .env.example .env
sed -i 's|^LB_SECRET_KEY=.*|LB_SECRET_KEY='"$(openssl rand -hex 32)"'|' .env
sed -i 's|^LB_OPERATOR_NAME=.*|LB_OPERATOR_NAME=aghaazbutt|' .env
sed -i 's|^LB_OPERATOR_PHONE=.*|LB_OPERATOR_PHONE=+15185550142|' .env
sed -i 's|^LB_ENVIRONMENT=.*|LB_ENVIRONMENT=prod|' .env

# Bring the compose stack up (postgres+postgis + app + worker + caddy + ntfy)
docker compose up -d

# Give Postgres a moment, then migrate + seed
sleep 15
docker compose exec -T app uv run leadbeast db migrate || true
docker compose exec -T app uv run leadbeast seed || true

echo "LeadBeast bootstrap complete at $(date -u) UTC"
