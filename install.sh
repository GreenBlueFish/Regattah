#!/bin/bash
# Installs the hub on a Raspberry Pi or any Debian-based Linux (Parrot included) and starts it on boot.
# Run it again after a git pull. It keeps your data and password.
set -eu
cd "$(dirname "$(readlink -f "$0")")"
PORT="${HUB_PORT:-8090}"
SERVICE=regattah-hub
[ "$(id -u)" != 0 ] || { echo "Run this as your normal user, without sudo. It asks for sudo when it needs it."; exit 1; }
case "$PWD" in *[[:space:]%]*) echo "Move this folder somewhere without spaces or % in its path first."; exit 1;; esac

if ! systemctl is-active --quiet $SERVICE && ss -ltn | grep -q ":$PORT "; then
  echo "Something else is already using port $PORT. Pick another, for example: HUB_PORT=8091 ./install.sh"; exit 1
fi
python3 -c 'import venv, ensurepip' 2>/dev/null || { sudo apt-get update; sudo apt-get install -y python3-venv; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "This needs Python 3.9 or newer."; exit 1; }
[ -x venv/bin/python ] || python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt
# The more reliable way to get stock prices. There is a fallback, so carry on if this machine can't install it.
venv/bin/pip install --quiet yfinance || echo "Couldn't install yfinance. Stock and New York metal prices will use a less reliable route."
mkdir -p data && chmod 700 data
venv/bin/python -m hub.auth --if-missing

sudo tee /etc/systemd/system/$SERVICE.service >/dev/null <<UNIT
[Unit]
Description=Regattah hub
Wants=network-online.target
After=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$PWD
Environment=HUB_PORT=$PORT
ExecStart=$PWD/venv/bin/python -m hub
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --quiet $SERVICE
sudo systemctl restart $SERVICE

for _ in $(seq 30); do
  if python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$PORT/health', timeout=2)" 2>/dev/null; then
    echo; echo "The hub is running. On your Wi-Fi, open:"
    echo "  http://$(hostname -I | awk '{print $1}'):$PORT"
    echo "  http://$(hostname).local:$PORT"
    if command -v tailscale >/dev/null && IP=$(tailscale ip -4 2>/dev/null); then echo "From anywhere, on a device with Tailscale:"; echo "  http://$IP:$PORT"; fi
    echo; echo "Now check that the price and inflation sources answer from here:"; echo "  venv/bin/python scripts/check.py"
    exit 0
  fi
  sleep 1
done
echo "The hub didn't start. See why with: journalctl -u $SERVICE -n 50"; exit 1
