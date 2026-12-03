#!/usr/bin/env bash
# Deploy the demo to a Verda CPU instance: backend/ on port 80 and server/ (sellers, CREEM) on 8787, both as
# systemd services.   bash backend/scripts/deploy_verda.sh <ip> [ssh key]
# Copies backend/.env and server/.env, pointed at the server's public address. Data on the server is kept.
set -euo pipefail
IP="$1"; KEY="${2:-$HOME/.ssh/verda_spread}"
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new root@$IP"
cd "$(dirname "$0")/../.."

tar --exclude=node_modules --exclude=.venv --exclude=data --exclude=.data --exclude=__pycache__ --exclude=.git \
    --exclude=.pytest_cache --exclude=.env --exclude=vendor-docs -czf /tmp/arctic.tgz backend server
grep -v -E '^(PUBLIC_URL|VERDA_|ADS_SERVER_URL|ADS_PUBLIC_URL)=' backend/.env > /tmp/backend.env
printf 'PUBLIC_URL=http://%s\nADS_SERVER_URL=http://localhost:8787\nADS_PUBLIC_URL=http://%s:8787\n' "$IP" "$IP" >> /tmp/backend.env
grep -v -E '^(PUBLIC_URL|SCHEDULER)=' server/.env > /tmp/server.env
printf 'PUBLIC_URL=http://%s:8787\nSCHEDULER=off\n' "$IP" >> /tmp/server.env

scp -i "$KEY" -o StrictHostKeyChecking=accept-new /tmp/arctic.tgz /tmp/backend.env /tmp/server.env "root@$IP:/tmp/"
rm -f /tmp/backend.env /tmp/server.env
$SSH 'bash -s' <<'REMOTE'
set -e
mkdir -p /opt/arctic && cd /opt/arctic && tar xzf /tmp/arctic.tgz
# older deploys put backend/ directly in /opt/arctic: keep its database
if [ -d /opt/arctic/data ] && [ ! -d /opt/arctic/backend/data ]; then mv /opt/arctic/data /opt/arctic/backend/data; fi
mv /tmp/backend.env backend/.env && mv /tmp/server.env server/.env && chmod 600 backend/.env server/.env
command -v uv >/dev/null || (curl -LsSf https://astral.sh/uv/install.sh | sh)
command -v node >/dev/null || (curl -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null && apt-get install -y -qq nodejs >/dev/null)
export PATH="$HOME/.local/bin:$PATH"
(cd backend && uv sync -q --python 3.12)
(cd server && npm install --silent --no-audit --no-fund)
cat > /etc/systemd/system/arctic.service <<UNIT
[Unit]
Description=Arctic Express backend (research agent, UI, MCP)
After=network-online.target arctic-server.service
[Service]
WorkingDirectory=/opt/arctic/backend
ExecStart=/root/.local/bin/uv run uvicorn app.main:app --host 0.0.0.0 --port 80
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/arctic-server.service <<UNIT
[Unit]
Description=Arctic Express server (sellers, credits, CREEM)
After=network-online.target
[Service]
WorkingDirectory=/opt/arctic/server
ExecStart=/usr/bin/npm start
KillSignal=SIGINT
TimeoutStopSec=15
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q arctic-server arctic && systemctl restart arctic-server
for i in $(seq 1 40); do curl -s localhost:8787/healthz >/dev/null && break; sleep 2; done
systemctl restart arctic
sleep 5 && curl -s localhost/health; echo; curl -s localhost:8787/healthz
REMOTE
