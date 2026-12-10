#!/bin/bash
# Host firewall + exposure check for a Docker host running this stack (Debian/Ubuntu, ufw).
# Idempotent: safe to re-run on every deploy. Run as root: `make harden-host` or `sudo ./scripts/harden-host.sh`.
# See docs/SERVER_HARDENING.md.
#
# Layers (this script owns 2 and checks 1 and 3, which live in docker-compose.yml):
#   1. compose publishes every container port on 127.0.0.1 and raises web's nofile limit
#   2. ufw: deny all incoming except SSH (plus ALLOW_PORTS, e.g. "80 443" for a reverse proxy on the host).
#      A tunnel (e.g. Cloudflare Tunnel) only makes outbound connections and needs no open port.
#   3. compose health checks, so a hung web, or one whose critical health checks fail, shows "unhealthy" instead of "Up"
#
# ufw does NOT filter ports that Docker publishes on 0.0.0.0 (Docker writes its own iptables rules ahead of ufw),
# which is why layer 1 matters and this script warns about public listeners.
#
# Environment:
#   SSH_PORT       SSH port to keep open (default 22)
#   ALLOW_PORTS    extra TCP ports to open, space separated (default: none)
#   PRIVATE_PORTS  ports that must not listen on a public interface (default: "5432 6379 8080")
#   PUBLIC_URL     optional https://... address to check end to end
set -euo pipefail

SSH_PORT="${SSH_PORT:-22}"
ALLOW_PORTS="${ALLOW_PORTS:-}"
PRIVATE_PORTS="${PRIVATE_PORTS:-5432 6379 8080}"

if [ "$(id -u)" -ne 0 ]; then
  echo "must run as root" >&2
  exit 1
fi

if ! command -v ufw >/dev/null; then
  echo "ufw not installed - installing"
  apt-get update -qq && apt-get install -y -qq ufw
fi

# Never lock ourselves out: the SSH allow rule goes in before enabling.
ufw allow "${SSH_PORT}/tcp" comment "ssh" >/dev/null
for port in $ALLOW_PORTS; do
  ufw allow "${port}/tcp" >/dev/null
done
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw logging low >/dev/null
if ufw status | grep -q "^Status: active"; then
  echo "ufw already active"
else
  ufw --force enable
fi
systemctl enable ufw >/dev/null 2>&1 || true

echo "--- ufw"
ufw status verbose | sed -n '1,4p;/^To/,$p'

# Layer-1 check: docker-compose must publish container ports on loopback only.
echo "--- public listeners on container ports"
bad=0
for port in $PRIVATE_PORTS; do
  if ss -ltn "sport = :${port}" | grep -qE "(0\.0\.0\.0|\*|\[::\]):${port}\b"; then
    echo "WARNING: port ${port} listens on a public interface (should be 127.0.0.1 - check docker-compose.yml ports:)"
    bad=1
  fi
done
[ "$bad" -eq 0 ] && echo "none (all bound to loopback)"

# Layer-3 check: every container should report healthy; an "unhealthy" web hangs or fails a critical health check
# (make health says which).
echo "--- container health"
docker ps --format '{{.Names}}\t{{.Status}}' 2>/dev/null || true

if [ -n "${PUBLIC_URL:-}" ]; then
  echo "--- public URL check"
  code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$PUBLIC_URL" || echo 000)
  echo "${PUBLIC_URL} -> HTTP ${code}"
  case "$code" in
    2*|3*) ;;
    *) echo "WARNING: site not reachable at ${PUBLIC_URL} - check the reverse proxy or tunnel before blaming the firewall"; exit 1 ;;
  esac
fi
