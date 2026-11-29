#!/usr/bin/env bash
# Publish Kestrel on the Mac's system cloudflared tunnel (run with sudo).
#  1. finds the cloudflared LaunchDaemon and the config file it really uses
#  2. detects dashboard-managed (token) tunnels, where local ingress rules are ignored
#  3. adds HOST -> http://localhost:PORT before the catch-all rule (backing the config up first)
#  4. validates, restarts that one cloudflared service, and checks the public URL
set -uo pipefail
HOST=${KESTREL_HOSTNAME:-kestrel.fueldeskpro.com}
PORT=${KESTREL_PORT:-8740}
CFG=${1:-}
CF=$(command -v cloudflared || ls /opt/homebrew/bin/cloudflared /usr/local/bin/cloudflared 2>/dev/null | head -1)
PB=/usr/libexec/PlistBuddy
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }
[ -n "$CF" ] || { echo "cloudflared not found"; exit 1; }

echo "== cloudflared services"
LABEL=""; ARGS=""
for p in /Library/LaunchDaemons/*.plist; do
  if grep -qi cloudflared "$p" 2>/dev/null; then
    l=$($PB -c "Print :Label" "$p" 2>/dev/null)
    a=$($PB -c "Print :ProgramArguments" "$p" 2>/dev/null | tr -s ' \n' ' ')
    echo "  $l ($p):$a"
    if [ -z "$LABEL" ]; then LABEL=$l; ARGS=$a; fi
  fi
done
ps -axo pid,command | grep "[c]loudflared" | sed 's/^/  running: /'
[ -n "$LABEL" ] || echo "  no cloudflared LaunchDaemon found in /Library/LaunchDaemons"

if echo "$ARGS" | grep -q -- "--token"; then
  echo
  echo "This tunnel is managed in the Cloudflare dashboard (it runs with --token), so local ingress rules are ignored."
  echo "Add the route there: Zero Trust > Networks > Tunnels > (your tunnel) > Public Hostname > Add"
  echo "  Subdomain: ${HOST%%.*}   Domain: ${HOST#*.}   Service: HTTP  localhost:$PORT"
  exit 2
fi

if [ -z "$CFG" ]; then
  CFG=$(echo "$ARGS" | sed -n 's/.*--config[= ]\([^ ]*\).*/\1/p')
  [ -n "$CFG" ] || CFG=/etc/cloudflared/config.yml
fi
echo "== config: $CFG"
[ -f "$CFG" ] || { echo "No $CFG"; exit 1; }

if grep -q "hostname: *$HOST" "$CFG"; then
  echo "  route for $HOST is already present"
else
  cp "$CFG" "$CFG.bak.$(date +%Y%m%d%H%M%S)"
  /usr/bin/python3 - "$CFG" "$HOST" "$PORT" <<'PY' || exit 1
import sys, re
cfg, host, port = sys.argv[1:4]
lines = open(cfg).read().splitlines()
idx = next((i for i, l in enumerate(lines) if re.match(r"\s*-\s*service:\s*http_status:\d+", l)), None)
if idx is None:
    sys.exit("Could not find the catch-all '- service: http_status:404' rule; add the route by hand")
indent = re.match(r"(\s*)-", lines[idx]).group(1)
lines[idx:idx] = [f"{indent}- hostname: {host}", f"{indent}  service: http://localhost:{port}"]
open(cfg, "w").write("\n".join(lines) + "\n")
print(f"  added {host} -> http://localhost:{port}")
PY
fi
grep -n -B1 -A1 "$HOST" "$CFG" | sed 's/^/  /'

echo "== validate"
"$CF" tunnel --config "$CFG" ingress validate || exit 1
"$CF" tunnel --config "$CFG" ingress rule "https://$HOST"

echo "== restart"
if [ -n "$LABEL" ]; then
  launchctl kickstart -k "system/$LABEL" && echo "  restarted $LABEL"
else
  echo "  restart cloudflared yourself (no LaunchDaemon found)"
fi

echo "== check"
code=000
for i in 1 2 3 4 5 6 7 8 9 10; do
  sleep 3
  code=$(curl -s -o /dev/null -w "%{http_code}" "https://$HOST/healthz" || echo 000)
  [ "$code" = 200 ] && break
done
echo "  https://$HOST/healthz -> HTTP $code"
local=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$PORT/healthz" || echo 000)
echo "  http://127.0.0.1:$PORT/healthz -> HTTP $local"
[ "$code" = 200 ] && echo "Kestrel is live at https://$HOST" || { echo "Not live yet. Paste this output to Claude."; exit 3; }
