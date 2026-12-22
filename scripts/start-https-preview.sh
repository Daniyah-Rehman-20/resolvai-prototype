#!/usr/bin/env bash
# Start a temporary email-restricted preview, not a production deployment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
allowed="${1:-}"
if [[ -z "$allowed" ]]; then
  echo "Usage: bash scripts/start-https-preview.sh 'you@example.com,reviewer@example.com'"
  exit 2
fi
IFS=, read -r -a emails <<< "$allowed"
for email in "${emails[@]}"; do
  if [[ ! "$email" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
    echo "Use specific comma-separated email addresses, without spaces or wildcards."
    exit 2
  fi
done
if sudo docker container inspect payresolve-https-tunnel >/dev/null 2>&1; then
  echo "A preview tunnel container already exists."
  echo "Check: sudo docker logs payresolve-https-tunnel"
  echo "To replace the link: sudo docker rm -f payresolve-https-tunnel"
  exit 1
fi
compose=(sudo docker compose -f docker-compose.yml -f compose.local-ai.yml -f compose.https-preview.yml)
"${compose[@]}" up -d --build --wait web
"${compose[@]}" up -d --no-deps --force-recreate --wait preview-proxy
"${compose[@]}" --profile https-preview-tunnel pull preview-tunnel
"${compose[@]}" --profile https-preview-tunnel run -d --no-deps --name payresolve-https-tunnel preview-tunnel \
  tunnel --no-autoupdate --url http://preview-proxy:8080 --allowed-mail "$allowed"
for ((attempt=0; attempt<30; attempt++)); do
  if [[ "$(sudo docker inspect -f '{{.State.Running}}' payresolve-https-tunnel)" != "true" ]]; then
    echo "The protected tunnel stopped. Inspect: sudo docker logs payresolve-https-tunnel"
    exit 1
  fi
  url="$(sudo docker logs payresolve-https-tunnel 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | head -n 1 || true)"
  if [[ -n "$url" ]]; then
    printf '\nTemporary HTTPS preview: %s/support\n' "$url"
    echo "Only the allowed email addresses should be able to open it."
    echo "Verify the email gate and test with synthetic cases only."
    echo "Stop the preview: sudo docker rm -f payresolve-https-tunnel"
    exit 0
  fi
  sleep 2
done
echo "No preview URL yet. Inspect: sudo docker logs payresolve-https-tunnel"
exit 1
