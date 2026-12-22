#!/usr/bin/env bash
# Expose a synthetic-data-only demo over a trusted IP-address certificate.
# Does not modify security group rules or rebuild the app.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ "$#" -ne 1 || "$1" != "--public-demo" ]]; then
  echo "Usage: bash scripts/start-ip-https.sh --public-demo"
  echo "Requires public TCP 80/443, a healthy preview-proxy, and synthetic test data only."
  exit 2
fi

# Use only the non-secret public-IP metadata value; never print the IMDS token.
token="$(curl -fsS --max-time 5 -X PUT \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' \
  http://169.254.169.254/latest/api/token)"
public_ip="$(curl -fsS --max-time 5 \
  -H "X-aws-ec2-metadata-token: $token" \
  http://169.254.169.254/latest/meta-data/public-ipv4)"
unset token
if ! python3 - "$public_ip" <<'PY'
import ipaddress, sys
try:
    addr = ipaddress.IPv4Address(sys.argv[1])
except ValueError:
    raise SystemExit(1)
raise SystemExit(0 if addr.is_global and not addr.is_multicast else 1)
PY
then
  echo "No valid public EC2 IPv4 address was detected."
  exit 1
fi

if ! curl -fsS --max-time 5 http://127.0.0.1:8080/api/health/ready >/dev/null; then
  echo "The existing loopback preview gateway is unhealthy; investigate it before exposing HTTPS."
  exit 1
fi
echo "Direct HTTPS demo on $public_ip. Public web access; use fictional test data only."
compose=(sudo env "PUBLIC_IP=$public_ip" docker compose -f docker-compose.yml -f compose.local-ai.yml -f compose.https-preview.yml -f compose.ip-https.yml)
"${compose[@]}" config --quiet
if sudo docker container inspect payresolve-https-tunnel >/dev/null 2>&1; then
  sudo docker rm -f payresolve-https-tunnel
fi
"${compose[@]}" up -d --no-deps ip-https

# Connect locally, preserving the public IPv4 certificate identity. No -k or
# certificate-check bypass. ACME validation and inbound access are external.
for ((attempt=0; attempt<30; attempt++)); do
  if curl -fsS --connect-to "$public_ip:443:127.0.0.1:443" \
      --connect-timeout 3 --max-time 8 "https://$public_ip/api/health/ready" >/dev/null 2>&1 &&
     curl -fsS --connect-to "$public_ip:443:127.0.0.1:443" \
      --connect-timeout 3 --max-time 8 --output /dev/null "https://$public_ip/support"; then
    printf '\nTrusted HTTPS and API readiness verified locally.\nPublic demo: https://%s/support\n' "$public_ip"
    echo "Confirm that the same URL opens from an external browser."
    echo "Caddy renews the short-lived certificate automatically while the IP and inbound ports remain available."
    exit 0
  fi
  sleep 4
done
echo "Direct HTTPS is not verified yet. Check the AWS inbound rules and certificate logs."
echo "Command: sudo docker logs resolvai-prototype-ip-https-1 --tail 50"
exit 1
