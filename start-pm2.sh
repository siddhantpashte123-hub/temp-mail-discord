#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10+ is required." >&2; exit 1
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 10):
    raise SystemExit("Python 3.10 or newer is required.")
PY
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js/npm is required to install PM2. Install Node.js 18+ and run again." >&2; exit 1
fi

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo
  read -r -s -p "Paste your Discord bot token (input hidden): " token
  echo
  if [[ -z "$token" ]]; then echo "Token cannot be empty." >&2; exit 1; fi
  TOKEN_VALUE="$token" .venv/bin/python - <<'PY'
import os
from pathlib import Path
p = Path(".env")
s = p.read_text()
s = s.replace("DISCORD_BOT_TOKEN=", "DISCORD_BOT_TOKEN=" + os.environ["TOKEN_VALUE"], 1)
p.write_text(s)
p.chmod(0o600)
PY
  unset token
else
  echo "Using existing .env configuration."
fi

if ! command -v pm2 >/dev/null 2>&1; then
  npm install --global pm2
fi
pm2 startOrRestart ecosystem.config.cjs --update-env
pm2 save
printf '\nBot is running under PM2. Check it with: pm2 status\nLogs: pm2 logs temp-mail-discord\n'
if [[ "$(id -u)" == "0" ]]; then
  echo "For boot persistence, run: pm2 startup systemd -u root --hp /root"
  echo "Then run the exact sudo command PM2 prints, followed by: pm2 save"
else
  echo "For boot persistence, run: pm2 startup"
  echo "Run the exact command PM2 prints, then run: pm2 save"
fi
