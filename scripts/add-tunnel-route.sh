#!/usr/bin/env bash
# Add kestrel.fueldeskpro.com -> http://localhost:8740 to the fueldeskpro-mac tunnel's ingress (run with sudo).
# Backs up the config, inserts the rule before the catch-all, validates, and restarts the cloudflared service.
set -euo pipefail
CFG=${1:-/etc/cloudflared/config.yml}
HOST=${KESTREL_HOSTNAME:-kestrel.fueldeskpro.com}
PORT=${KESTREL_PORT:-8740}
[ -f "$CFG" ] || { echo "No $CFG"; exit 1; }
if grep -q "hostname: *$HOST" "$CFG"; then echo "$HOST is already in $CFG"; else
  cp "$CFG" "$CFG.bak.$(date +%Y%m%d%H%M%S)"
  /usr/bin/python3 - "$CFG" "$HOST" "$PORT" <<'PY'
import sys, re
cfg, host, port = sys.argv[1:4]
lines = open(cfg).read().splitlines()
idx = next((i for i, l in enumerate(lines) if re.match(r"\s*-\s*service:\s*http_status:404", l)), None)
if idx is None:
    sys.exit("Could not find the catch-all '- service: http_status:404' rule; add the route by hand")
indent = re.match(r"(\s*)-", lines[idx]).group(1)
rule = [f"{indent}- hostname: {host}", f"{indent}  service: http://localhost:{port}"]
lines[idx:idx] = rule
open(cfg, "w").write("\n".join(lines) + "\n")
print(f"Added {host} -> http://localhost:{port}")
PY
fi
CF=$(command -v cloudflared || echo /opt/homebrew/bin/cloudflared)
"$CF" tunnel --config "$CFG" ingress validate
"$CF" tunnel --config "$CFG" ingress rule "https://$HOST"
launchctl kickstart -k system/com.cloudflare.cloudflared 2>/dev/null || { launchctl stop com.cloudflare.cloudflared 2>/dev/null; launchctl start com.cloudflare.cloudflared; }
echo "cloudflared restarted"
