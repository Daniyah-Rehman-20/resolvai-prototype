#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/sudo" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK_LOG"
case "$*" in
  "docker container inspect payresolve-https-tunnel") [[ "${MOCK_EXISTING:-0}" == "1" ]] ;;
  "docker inspect -f {{.State.Running}} payresolve-https-tunnel") echo true ;;
  "docker logs payresolve-https-tunnel") echo 'https://mock-only.trycloudflare.com' ;;
  *) exit 0 ;;
esac
MOCK
chmod +x "$tmp/sudo"
export PATH="$tmp:$PATH" MOCK_LOG="$tmp/commands"
touch "$MOCK_LOG"
if bash scripts/start-https-preview.sh >/dev/null; then
  echo "FAIL: Missing mode unexpectedly succeeded"
  exit 1
fi
if bash scripts/start-https-preview.sh 'bad-email' >/dev/null; then
  echo "FAIL: Invalid allowlist unexpectedly succeeded"
  exit 1
fi
if bash scripts/start-https-preview.sh 'you@example.com,' >/dev/null; then
  echo "FAIL: Trailing empty email unexpectedly succeeded"
  exit 1
fi
test ! -s "$MOCK_LOG"
bash scripts/start-https-preview.sh 'you@example.com,reviewer@example.com' >/dev/null
grep -Fq -- '--allowed-mail you@example.com,reviewer@example.com' "$MOCK_LOG"
if grep -Fq 'docker rm -f payresolve-https-tunnel' "$MOCK_LOG"; then exit 1; fi
: > "$MOCK_LOG"
MOCK_EXISTING=1 bash scripts/start-https-preview.sh --public-demo >/dev/null
grep -Fxq 'docker rm -f payresolve-https-tunnel' "$MOCK_LOG"
grep -Fq -- '--url http://preview-proxy:8080' "$MOCK_LOG"
if grep -Fq -- '--allowed-mail' "$MOCK_LOG"; then exit 1; fi
: > "$MOCK_LOG"
if MOCK_EXISTING=1 bash scripts/start-https-preview.sh 'you@example.com' >/dev/null; then
  echo "FAIL: Protected mode replaced an existing tunnel"
  exit 1
fi
if grep -Fq 'docker rm -f payresolve-https-tunnel' "$MOCK_LOG"; then exit 1; fi
echo "PASS: Public mode, protected mode, replacement and invalid-input checks."
