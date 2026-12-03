#!/usr/bin/env bash
# Keep Kestrel running on macOS: starts at login, restarts if it stops.
# Safe to re-run. Verifies Kestrel answers on its port and prints the log if it does not.
set -uo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=com.merolaagi.kestrel
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UIDN=$(id -u)
PORT=$(grep -E '^KESTREL_PORT=' "$DIR/.env" 2>/dev/null | cut -d= -f2)
PORT=${PORT:-8740}
LOG="$DIR/data/kestrel.log"
mkdir -p "$HOME/Library/LaunchAgents" "$DIR/data"
chmod +x "$DIR/serve.sh"

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/serve.sh</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PL
plutil -lint "$PLIST" >/dev/null || { echo "The LaunchAgent file is invalid: $PLIST"; exit 1; }

echo "== stopping any old Kestrel"
launchctl bootout "gui/$UIDN/$LABEL" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null || true
pkill -f "uvicorn app.main:app" 2>/dev/null || true
for i in $(seq 1 10); do pgrep -f "uvicorn app.main:app" >/dev/null || break; sleep 1; done
if pgrep -f "uvicorn app.main:app" >/dev/null; then echo "  an old Kestrel would not stop; forcing it"; pkill -9 -f "uvicorn app.main:app" || true; sleep 1; fi

echo "== starting $LABEL"
echo "---- $(date) install-launchd" >> "$LOG"
if ! launchctl bootstrap "gui/$UIDN" "$PLIST" 2>/tmp/kestrel-launchd.err; then
  echo "  bootstrap said: $(cat /tmp/kestrel-launchd.err); trying launchctl load"
  launchctl load -w "$PLIST" || echo "  launchctl load failed too"
fi
launchctl enable "gui/$UIDN/$LABEL" 2>/dev/null || true
launchctl kickstart -k "gui/$UIDN/$LABEL" 2>/dev/null || launchctl start "$LABEL" 2>/dev/null || true

echo "== waiting for Kestrel on port $PORT (first start after an update installs packages; up to 3 minutes)"
for i in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    echo "  Kestrel is up: $(curl -s "http://127.0.0.1:$PORT/healthz")"
    exit 0
  fi
  sleep 2
done

echo "Kestrel did not answer. launchd status:"
launchctl print "gui/$UIDN/$LABEL" 2>/dev/null | grep -E "state|last exit|pid|runs" | sed 's/^/  /'
echo "Last 40 log lines ($LOG):"
tail -40 "$LOG"
echo
echo "Paste this output to Claude, or run ./serve.sh in the foreground to see the error directly."
exit 1
