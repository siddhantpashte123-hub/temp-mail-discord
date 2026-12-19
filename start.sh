#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required. Install Python 3.10+ and run this again." >&2
  exit 1
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 10):
    raise SystemExit("Python 3.10 or newer is required.")
PY

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo
  read -r -s -p "Paste your Discord bot token (input hidden): " token
  echo
  if [[ -z "$token" ]]; then echo "Token cannot be empty." >&2; exit 1; fi
  TOKEN_VALUE="$token" python3 - <<'PY'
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
exec python bot.py
