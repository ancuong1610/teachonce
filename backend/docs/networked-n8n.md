# Sprint 4: your own networked n8n

This is a local, single-user test-account environment for Gmail → Google
Sheets. Each teammate runs their own instance and signs in to their own test
accounts. It does not configure TeachOnce account sign-in (#17/#15), import
workflows, run trials, enable live execution or enable schedules.

This setup is optional: an existing supported 2.36.7 or 2.38.7 container
can also be used with the [trial guide](trial.md).

## Start and verify

From the repository root, with Docker Desktop running:

```text
docker compose -f docker-compose.n8n-online.yaml up -d --wait
docker compose -f docker-compose.n8n-online.yaml ps
docker exec teachonce-sprint4-n8n n8n --version
```

Open http://localhost:5678 and create your local n8n owner account. This is
separate from signing into Google. The image is pinned to 2.38.7. If port 5678
is occupied, stop here and identify the existing service; do not remove another
teammate's instance. Readiness is available at
http://localhost:5678/healthz/readiness.

The standalone Compose file has its own project (`teachonce-sprint4`),
container (`teachonce-sprint4-n8n`), volume (`teachonce-sprint4_online_data`)
and bridge network. Google HTTPS endpoints are reachable outbound; the editor
port is bound only to IPv4 loopback. Do not combine this file with
`docker-compose.n8n.yaml`: that is the isolated offline lab. Do not expose this
HTTP editor on a LAN, public host or tunnel; its local cookie setting is not a
deployment configuration. This also is not the eventual multi-user hosted
service.

Credentials and n8n's generated encryption key persist in the Docker volume,
not the repository. Do not dump or commit the volume/config/credential exports.
No shared key or test-account password is supplied. Execution content saving
is disabled for success, failure and manual runs; this is not a guarantee that
all operational metadata or manually saved node data is absent. Never pin real
email content in the editor or paste raw execution output into a public issue.

## Connect only when the owner is ready

Follow [trial setup](trial.md) for the Google OAuth callback, Gmail credential,
Google Sheets credential, test sheet headers and IDs. The callback for this
local instance is:

```text
http://localhost:5678/rest/oauth2-credential/callback
```

Put client secrets only into n8n's credential UI. The host backend needs only
credential/resource IDs. Keep this explicit setting in its local environment:

```text
TEACHONCE_LIVE_RUN_ENABLED=false
```

In Sheets mode use `TEACHONCE_TRIAL_CONTAINER_NAME=teachonce-sprint4-n8n` and
the other Sheets settings from the trial guide. Use a fresh Sheets draft;
old Excel drafts cannot be converted merely by changing environment variables.
Run the backend on the host: its existing runner needs Docker CLI access.
Do not mount the Docker socket into the development API container for this.
Keep the API bound to loopback; account authentication is still pending.

## Compact QA handoff

Before Google sign-in, verify only Compose readiness, version and editor
reachability. These checks do not prove Google authentication works.

After the owner supplies test accounts, a dedicated test sheet and approval
for the exact external actions:

1. Connect the Google credentials and confirm the intended resources.
2. Preview a newly recorded Sheets workflow: it reads Gmail and shows a row
   without accessing or writing the sheet. This does not prove sheet permissions.
   After confirming the preview, the real test can append up to five matching
   emails to the test sheet, skipping rows already there; it does not mark
   emails or send summary mail.
3. Before any later live run, inspect/reset the trial rows in the test sheet
   as needed: trial emails were not marked, so a live run may append them again.
4. Only with separate approval/configuration for live actions, run once,
   inspect rows/handled emails/summary, then repeat to check duplicates.
   Leave daily schedules off. See [run configuration](runs.md) and the
   [Sheets credential/destination settings](trial.md#google-sheets-mode).

Record the exact candidate SHA and redacted counts/status in the PR. Reuse
existing offline evidence; do not claim a real-account pass without observing it.

## Stop and retain your setup

```text
docker compose -f docker-compose.n8n-online.yaml stop
docker compose -f docker-compose.n8n-online.yaml up -d --wait
```

`down` removes only this project's container/network and keeps its volume.
Do not add `--volumes` unless you intend to erase this instance's credentials,
owner account and workflows. Revoke test-account access in Google separately
when finished. TeachOnce does not delete your n8n credentials or test sheet.

References: n8n's [Docker setup](https://docs.n8n.io/hosting/installation/docker/)
and [execution-data settings](https://docs.n8n.io/hosting/configuration/environment-variables/executions/).
This project's image remains pinned to the agreed 2.38.7 version.
