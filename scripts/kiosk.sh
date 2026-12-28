#!/bin/bash
# Turns a Linux laptop into a wall screen: opens a screen page full-screen and stops it going to sleep.
#   scripts/kiosk.sh http://raspberrypi.local:8090/screen/yoga            open it now
#   scripts/kiosk.sh --autostart http://raspberrypi.local:8090/screen/yoga   and at every login
# Press Alt+F4 to close it.
set -eu
AUTO="$HOME/.config/autostart/regattah-screen.desktop"
if [ "${1:-}" = --autostart ]; then
  mkdir -p "$(dirname "$AUTO")"
  printf '[Desktop Entry]\nType=Application\nName=Regattah screen\nExec="%s" "%s"\n' "$(readlink -f "$0")" "${2:?Give the screen address}" > "$AUTO"
  echo "It will open at every login. To stop that, delete $AUTO"; shift
fi
URL="${1:?Give the screen address, like http://raspberrypi.local:8090/screen/yoga}"
case "$URL" in http://*|https://*) ;; *) echo "The address must start with http://"; exit 1;; esac

# Wait for the Wi-Fi and the hub, so it doesn't open on an error page.
until python3 -c 'import sys,urllib.request as u; u.urlopen(sys.argv[1], timeout=4)' "$URL" 2>/dev/null; do sleep 3; done
if command -v xset >/dev/null && [ -n "${DISPLAY:-}" ]; then xset s off -dpms || true; fi
BROWSER=""
for b in chromium chromium-browser google-chrome firefox-esr firefox; do
  if command -v $b >/dev/null; then BROWSER=$b; break; fi
done
[ -n "$BROWSER" ] || { echo "Install Firefox or Chromium first."; exit 1; }
case "$BROWSER" in
  firefox*) set -- "$BROWSER" --kiosk "$URL";;
  *) set -- "$BROWSER" --kiosk --touch-events=enabled --noerrdialogs --disable-session-crashed-bubble "$URL";;
esac
if command -v systemd-inhibit >/dev/null; then exec systemd-inhibit --what=idle:sleep --why="Wall screen" "$@"; fi
exec "$@"
