# Operations runbook

## Deployment status and boundaries

The supplied Compose stack is a single-host baseline for testing and a controlled pilot after review. It has not been deployed to a public cloud, certified, or connected to a bank. `/support` persists real customer-provided intake; it does not establish a transaction's bank status. No refund or complaint is submitted to an external institution.

Voice is browser **record, upload, transcribe, reply**. An optional Twilio adapter adds incoming telephone recording turns. Continuous audio streaming, interruption handling and human call transfer remain separate integration tasks. Query extraction is conservative rule-based intake and can miss or combine questions; staff must review it.

## Start and verify

Follow the root README and set a random URL-safe `POSTGRES_PASSWORD` in the root `.env`. Keep `.env` out of source control. Run from the repository root:

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl --fail http://localhost:8000/health/ready
```

`/health` is process liveness. `/health/ready` requires PostgreSQL and Redis. Readiness does not test provider credentials, schema compatibility, or recording storage. Production API requests fail with 503 if Redis rate limiting is unavailable.

The API image runs `alembic upgrade head` before startup. For multiple replicas, run migration as a single release job, then start API workers; do not let workers race schema changes. Provision staff with the interactive command in README. Registration always creates customers. Verify with two accounts that each sees only their conversations, staff queue returns 403 for customers, and logout invalidates the session.

## Configuration and provider verification

`NEXT_PUBLIC_API_URL` is a browser-facing URL embedded at frontend build time. Changing it requires rebuilding `web`. `CORS_ORIGINS` must match the frontend origin, including scheme and port. Never expose API keys through `NEXT_PUBLIC_*` variables.

`SUPPORT_AI_API_KEY`, `SUPPORT_AI_BASE_URL`, `SUPPORT_AI_MODEL` configure optional replies. `VOICE_TRANSCRIPTION_API_KEY`, `VOICE_TRANSCRIPTION_BASE_URL`, `VOICE_TRANSCRIPTION_MODEL` configure transcription. Provider endpoints must use HTTPS. Configure keys through a server-side secret manager for a hosted deployment. Do not paste keys into chat, tickets or logs.

To check the **actual support inference path** (one synthetic provider request, which can incur charges; no database write or secret output), run:

```bash
docker compose exec -T api python -m scripts.check_ai
```

The command exits nonzero when chat would fall back to guided intake. The warning identifies missing/invalid key format, provider HTTP status and a recognized error code, network failure, or an invalid provider response. A 401 generally requires verifying the credential and project; a 429 with `insufficient_quota` or `credit_balance_exhausted` requires checking that project's API billing. A 404 with `model_not_found` requires checking the configured model's availability. The backend logs the same diagnostic for actual failed chat requests; raw provider messages, API keys and customer prompts are not logged by the diagnostics. Do not share an environment dump.

Without an AI key, saved chat receives a labeled `guided_intake` response. Without a voice key, upload returns 503 and chat remains available. Test paid providers with a short nonsensitive recording, verify real transcript and persisted query output, then delete the recording. Provider outage, invalid credentials and silence must show errors, never simulated transcripts.

For local Python development, provider services load configuration from the backend working directory where supported; explicitly exporting `VOICE_*` variables also works. Compose passes provider variables directly. The examples use PostgreSQL for deployment and SQLite only for local development. A real database does not supply real bank transaction records: an authorized bank/gateway integration is still required.

## Optional local AI demo (no metered model API)

For a private prototype using **synthetic cases only**, run:

```bash
bash scripts/start-local-ai.sh
```

The script uses the existing Compose project and its database/Redis volumes, starts an internal CPU-only Ollama service, downloads the quantized `qwen2.5:0.5b` model (about 398 MB plus the container image), rebuilds the API only, and probes the actual AI path. No OpenAI or Ollama cloud key is required; cloud features are disabled. The model port is not published. No existing secret in `.env` is overwritten, but the local Compose override supplies empty provider credentials and disables telephony and paid voice transcription. Browser text chat remains available.

The small local model classifies the payment concern into an allowlisted intent. The app renders bounded deterministic next steps and retains curated policy sources and user-reported facts. It does **not** use raw free-form model advice or guarantee financial outcomes. The response is labeled Local AI demo. This differs from the hosted generative support mode and is not suitable for real customer financial advice. The local model ignores hosted provider URL, model, and API key settings. Provider failure falls back to guided intake; it never retries against a hosted API.

The container limits resident memory to 1100 MB and CPU to one core; context and output are deliberately small, and the model unloads after each request. A 2 GB CPU-only instance is marginal, so downloads, memory, latency and health must be verified on the actual target. AWS instance, storage, IP, network, and burst-CPU charges may still apply; local inference is not a guarantee of free hosting. An initial image/model download requires network and disk space.

To verify again without paid inference:

```bash
sudo docker compose -f docker-compose.yml -f compose.local-ai.yml exec -T api python -m scripts.check_ai
```

To return to the original configuration, stop the model service with the overlay then recreate the API using only the original Compose file. Hosted AI and voice calls may incur charges if credentials are configured.

## Repeatable local AI evaluation

Run the checked-in synthetic evaluation on the active no-key deployment:

```bash
sudo docker compose -f docker-compose.yml -f compose.local-ai.yml exec -T api python -m scripts.evaluate_local_ai
```

The evaluation refuses hosted mode to prevent metered provider calls. It runs the
same local answer function and reports expected intent/route agreement, exact
expected policy-document agreement, response constraints, total passes and
latency for the small scripted dataset. It deliberately includes the random text
`fghjkl;`, unrelated questions, greetings, missing details, refund vs failed
payment, duplicate payments, unauthorized payments, and follow-ups.

Local input gating prevents unrelated or ambiguous messages from becoming payment
cases. An allowlisted model category must be supported by the report text;
the application can correct unsupported predictions. Follow-ups may inherit
recognized case details from the recent conversation, and do not create another
query row. In this prototype, policy selection is category- and payment-method-
grounded, not BM25 plus vector retrieval; the evaluation measures end-to-end
behavior, not raw Qwen accuracy or production retrieval precision.

## Private recordings and retention

Recordings and metadata live in the private `recordings` volume (`VOICE_STORAGE_DIR=/app/recordings`). Never mount it into the public frontend or static file server. The owner-authenticated recording API provides list, download and delete operations; see [VOICE.md](VOICE.md). Keep the underlying volume encrypted and access-controlled; Unix permissions do not encrypt files.

Compose uses `VOICE_RETENTION_DAYS=7` and `VOICE_MAX_UPLOAD_BYTES=10485760` by default. Set overrides in `.env` before startup. Existing recording expiration timestamps do not change when the configured retention period changes. Expiry is checked on access, but automatic deletion requires a scheduled command. Run hourly from a host scheduler, with the repository as working directory:

```bash
docker compose exec -T api python -m app.services.voice
```

Example crontab, replacing the checkout path and ensuring the job account can access Docker:

```cron
17 * * * * cd /srv/payresolve && docker compose exec -T api python -m app.services.voice >> /var/log/payresolve-retention.log 2>&1
```

Alert on command failure and unexpected disk growth. The command removes expired recordings and interrupted-write orphan audio; monitor malformed metadata separately. Deleting audio does not delete saved transcripts, messages or queries. Conversation/account deletion, exports, transcript retention and expired-session cleanup require additional lifecycle work before public launch. Backups and provider-held copies require their own retention policy. Multiple API replicas require a shared private volume or an object-storage implementation with durable metadata.

## Backup and restore

Set retention and encryption for backups outside the application host. A PostgreSQL snapshot and a recordings-volume snapshot must be coordinated; pause writes for a consistent combined backup. Do not include real customer data in CI or development fixtures.

Create a database archive with restrictive local permissions:

```bash
umask 077
docker compose exec -T postgres pg_dump -U payresolve -d payresolve -Fc > payresolve.dump
```

Restore into an **isolated test database**, never overwrite the live database during a drill:

```bash
docker compose exec -T postgres createdb -U payresolve payresolve_restore
docker compose exec -T postgres pg_restore -U payresolve -d payresolve_restore --exit-on-error < payresolve.dump
```

Confirm schema version and sample row counts, start an isolated API against the restored database and copied recordings volume, then verify owner access and retention. Record recovery time and acceptable data loss. Production backup scheduling and recovery targets are operator responsibilities. `docker compose down -v` destroys named volumes; normal `down` or restart does not.

## Release and rollback

Run frontend lint/typecheck/build and backend tests before release. CI additionally starts PostgreSQL and Redis, migrates an empty PostgreSQL database, verifies metadata drift, and exercises registration, persisted chat and owner isolation through the real API application. Unit tests use isolated SQLite fixtures; provider tests use mocks and do not prove real speech-provider or microphone compatibility. CI configuration is not evidence that a hosted run passed.

Record the deployed commit/image identifiers and take a tested backup before schema changes. Deploy only one migration runner. If startup fails, inspect migration and readiness errors without dumping secrets. Roll back application images only when the previous version supports the current schema. Otherwise use an assessed forward fix or restore the pre-release database and recording snapshot together. Do not blindly run Alembic downgrade on customer data.

## Public launch work still required

- Terminate TLS at a reverse proxy; configure trusted forwarded-client addresses so IP rate limits remain meaningful and client-spoofed headers are rejected. Microphone capture needs HTTPS outside localhost.
- Enforce ingress request-body and timeout limits before multipart parsing. Preserve authorization headers and set appropriate frontend microphone policy; do not copy the API's microphone-denial header onto the frontend.
- Add email verification, secure recovery, staff MFA and lifecycle administration. Review browser bearer-token storage and XSS protections.
- Establish notices, consent evidence, deletion/export workflows, provider processing agreements and region-specific policy review. Do not request OTPs, PINs, passwords, CVV or full card numbers. Text redaction is heuristic; raw audio can retain sensitive speech.
- Add PII-safe observability, alerts for database/Redis/provider failures, queue workload ownership, scheduled retention, dependency/image scanning, restore drills and load testing. Pin reviewed dependencies and images for reproducible releases.
- Integrate an authorized payment provider with signed events, idempotency, reconciliation and ownership checks. Keep financial actions behind reviewed staff workflows; support resolution is not settlement confirmation.
- For telephone calling, provision the Twilio number and credentials, verify signed callbacks and actual calls, validate recording/AI consent and disconnect handling, and complete telecom/privacy review. Streaming and human transfer remain unimplemented.

The legacy `render.yaml` is not a complete launch recipe: its ephemeral service storage cannot safely retain recordings. Use an approved persistent private disk and retention scheduler before enabling voice there, and verify the provider's current service plans separately.

## Temporary HTTPS interview preview

This is a small, synthetic-data-only demo, NOT a production launch. The local model remains enabled; no paid model API is invoked. Cloudflare Quick Tunnels provide a temporary URL. Protected preview mode accepts only exact email addresses; email protection requires cloudflared 2026.9.2 or newer. Public mode is an explicit opt-in for synthetic demos only. Do not share customer credentials, payment references or real dispute records. The Cloudflare tunnel is an external intermediary. Do not use it with sensitive data.

```bash
bash scripts/start-https-preview.sh 'you@example.com,reviewer@example.com'
```

For the requested unrestricted public demo, run the following instead (this replaces an existing preview tunnel and invalidates its old URL):

```bash
bash scripts/start-https-preview.sh --public-demo
```

Anyone with that link can visit; only ResolveAI's own authentication protects chat. Do not expose a database with real customer information. Use a demo-only deployment and stop the tunnel after your demonstration. The URL is temporary and changes when the tunnel is replaced.

Open the printed /support link in a fresh browser. In protected mode confirm the email verification gate appears, and in public mode confirm the app login page appears without the Cloudflare gate. Create a separate demo account, send a synthetic payment support query, and confirm the response. The proxy passes only support/auth requests and readiness checks to the API; the original containers stay private. The API rate limiter is shared across preview visitors, not a verified per-visitor control. Voice is disabled in local mode; the proxy limits request bodies to 128 KiB. If API or web containers are recreated, restart the proxy to refresh upstream DNS resolution.

Stop the temporary URL with `sudo docker rm -f payresolve-https-tunnel`. Restarting creates a different URL. The proxy remains bound to loopback only; to stop it too use `sudo docker compose -f docker-compose.yml -f compose.local-ai.yml -f compose.https-preview.yml stop preview-proxy`. The original localhost:3000 SSH workflow remains usable. AWS hosting can still consume credits. 

## Direct public-IP HTTPS fallback (no domain required)

When a Cloudflare Quick Tunnel reports NXDOMAIN, don't repeatedly regenerate it. For a demo-only EC2 instance with a public IPv4 address and no real customer data, use the separate direct-IP overlay with Caddy and Let's Encrypt short-lived IP certificates. Caddy automatically renews certificates, which expire after around six days. The URL is stable only while the allocated public IP is retained. AWS hosting/public IPv4 may incur charges. This is not a production release.

In the AWS EC2 security group, allow inbound IPv4 TCP port 80 and 443 from 0.0.0.0/0. Keep SSH appropriately restricted and do not expose 3000, 8000, 8080, 5432, 6379 or 11434. The script checks the pre-existing loopback preview gateway, stops only the previous Cloudflare preview tunnel and starts the separate Caddy service without rebuilding the app.

```bash
bash scripts/start-ip-https.sh --public-demo
```

The script retrieves only the EC2 public IPv4 using IMDSv2, checks the trusted certificate and routes locally (no certificate-validation bypass), and prints the URL after both checks pass. Verify it from an external browser and use a separate demo account and simulated payment details. If certificate issuance fails, check the security group and `sudo docker logs resolvai-prototype-ip-https-1 --tail 50`. If the IP changes, rerun the script to provision the new certificate. Never expose sensitive payment records. To stop public HTTPS: `sudo docker stop resolvai-prototype-ip-https-1` and remove the public 80/443 inbound rules when no longer needed. The original local stack is unaffected.

References: [Let's Encrypt IP certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability), [Caddy TLS configuration](https://caddyserver.com/docs/caddyfile/directives/tls).
