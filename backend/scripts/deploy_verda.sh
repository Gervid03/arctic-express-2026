#!/usr/bin/env bash
# Deploy backend/ to a Verda CPU instance as a systemd service on port 80.
#   bash scripts/deploy_verda.sh <ip> [ssh key]
# The local backend/.env is copied over with PUBLIC_URL set to the server, so Keenable's webhooks reach it.
set -euo pipefail
IP="$1"; KEY="${2:-$HOME/.ssh/verda_spread}"
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new root@$IP"
cd "$(dirname "$0")/.."

tar --exclude=.venv --exclude=data --exclude=__pycache__ --exclude=.pytest_cache --exclude=.env -czf /tmp/backend.tgz .
grep -v '^PUBLIC_URL=' .env | grep -v '^VERDA_' > /tmp/backend.env
echo "PUBLIC_URL=http://$IP" >> /tmp/backend.env

scp -i "$KEY" -o StrictHostKeyChecking=accept-new /tmp/backend.tgz /tmp/backend.env "root@$IP:/tmp/"
rm -f /tmp/backend.env
$SSH 'bash -s' <<'EOF'
set -e
mkdir -p /opt/arctic && cd /opt/arctic && tar xzf /tmp/backend.tgz && mv /tmp/backend.env .env && chmod 600 .env
command -v uv >/dev/null || (curl -LsSf https://astral.sh/uv/install.sh | sh)
export PATH="$HOME/.local/bin:$PATH"
uv sync -q --python 3.12
cat > /etc/systemd/system/arctic.service <<UNIT
[Unit]
Description=Arctic Express backend
After=network-online.target
[Service]
WorkingDirectory=/opt/arctic
ExecStart=/root/.local/bin/uv run uvicorn app.main:app --host 0.0.0.0 --port 80
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q arctic && systemctl restart arctic
sleep 4 && curl -s localhost/health
EOF
