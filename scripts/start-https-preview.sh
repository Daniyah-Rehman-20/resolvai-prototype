#!/usr/bin/env bash
# Start a temporary protected or explicit public preview, not a production deployment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="protected"
access_flags=()
if [[ "$#" -eq 1 && "$1" == "--public-demo" ]]; then
  mode="public"
  echo "PUBLIC DEMO: anyone with the link can visit. Synthetic test data only."
elif [[ "$#" -eq 1 ]]; then
  allowed="$1"
  IFS=, read -r -a emails <<< "$allowed"
  if [[ -z "$allowed" || "$allowed" == ,* || "$allowed" == *, || "$allowed" == *,,* ]]; then
    echo "Supply specific email addresses, separated by single commas."
    exit 2
  fi
  for email in "${emails[@]}"; do
    if [[ ! "$email" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
      echo "Use specific comma-separated email addresses, without spaces or wildcards."
      exit 2
    fi
  done
  access_flags=(--allowed-mail "$allowed")
else
  echo "Usage:"
  echo "  bash scripts/start-https-preview.sh 'you@example.com,reviewer@example.com'"
  echo "  bash scripts/start-https-preview.sh --public-demo"
  exit 2
fi
if sudo docker container inspect payresolve-https-tunnel >/dev/null 2>&1; then
  if [[ "$mode" == "public" ]]; then
    echo "Replacing the existing preview tunnel. Its previous URL will stop working."
    sudo docker rm -f payresolve-https-tunnel
  else
    echo "A preview tunnel container already exists. Inspect or stop it before starting a protected preview."
    echo "Check: sudo docker logs payresolve-https-tunnel"
    echo "Stop: sudo docker rm -f payresolve-https-tunnel"
    exit 1
  fi
fi
compose=(sudo docker compose -f docker-compose.yml -f compose.local-ai.yml -f compose.https-preview.yml)
"${compose[@]}" up -d --build --wait web
"${compose[@]}" up -d --no-deps --force-recreate --wait preview-proxy
"${compose[@]}" --profile https-preview-tunnel pull preview-tunnel
"${compose[@]}" --profile https-preview-tunnel run -d --no-deps --name payresolve-https-tunnel preview-tunnel \
  tunnel --no-autoupdate --url http://preview-proxy:8080 "${access_flags[@]}"
for ((attempt=0; attempt<30; attempt++)); do
  if [[ "$(sudo docker inspect -f '{{.State.Running}}' payresolve-https-tunnel)" != "true" ]]; then
    echo "The preview tunnel stopped. Inspect: sudo docker logs payresolve-https-tunnel"
    exit 1
  fi
  url="$(sudo docker logs payresolve-https-tunnel 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | head -n 1 || true)"
  if [[ -n "$url" ]]; then
    printf '\nTemporary HTTPS preview: %s/support\n' "$url"
    if [[ "$mode" == "public" ]]; then
      echo "Anyone with this URL may visit; ResolveAI login is still required for chat."
      echo "Open in a private browser and use synthetic cases only."
    else
      echo "Only the allowed email addresses should be able to open it."
      echo "Verify the email gate and test with synthetic cases only."
    fi
    echo "Stop the preview: sudo docker rm -f payresolve-https-tunnel"
    exit 0
  fi
  sleep 2
done
echo "No preview URL yet. Inspect: sudo docker logs payresolve-https-tunnel"
exit 1
