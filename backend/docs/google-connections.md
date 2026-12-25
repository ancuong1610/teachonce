# Google connections: local-owner test setup

This adds Google service authorization for Gmail and Sheets. It does not sign
users into TeachOnce, choose a spreadsheet, approve a workflow or enable runs.
The API still assumes one trusted owner on the local machine. This is not a
public or multi-user deployment. Microsoft remains outside this implementation.

Both OAuth and live execution default to off. Dashboard changes are owned by
Claude (#15); use a matching dashboard candidate before trying sign-in.

## Operator setup before a real-account test

1. Use your own n8n **2.38.7** instance, with its owner account initialized.
   Google credential import is pinned to this verified version; manual legacy
   credentials can still be used with the other supported n8n versions.
2. In your own Google Cloud project, enable Gmail API and Google Sheets API.
   Configure the consent screen and add the intended test accounts as test
   users when the External app is in Testing.
3. Create a Web application OAuth client with this exact redirect URI:
   `http://localhost:8000/api/v1/connections/google/callback`.
   This is the backend callback, not the manual n8n credential callback.
4. Configure the backend's private local environment:

```text
TEACHONCE_GOOGLE_CONNECTIONS_ENABLED=true
TEACHONCE_GOOGLE_CLIENT_ID=<your-client-id>
TEACHONCE_GOOGLE_CLIENT_SECRET=<your-client-secret>
TEACHONCE_GOOGLE_N8N_CONTAINER_NAME=<your-n8n-container>
TEACHONCE_GOOGLE_DASHBOARD_ORIGIN=http://localhost:5173
TEACHONCE_GOOGLE_CALLBACK_URL=http://localhost:8000/api/v1/connections/google/callback
TEACHONCE_LIVE_RUN_ENABLED=false
```

Use the same `localhost` hostname for both app and backend so the HttpOnly
SameSite cookie returns on the Google callback. Other dashboard ports are
allowed when configured explicitly; the callback path must stay as shown.
Only local HTTP URLs are supported by this first implementation. Bind the
backend to loopback; connection routes additionally require a loopback peer and
Host and reject forwarded/proxy headers. A forged Origin from another machine
is not sufficient. Connection data cannot be read from extension or other
browser origins; the exact dashboard origin is validated even when OAuth is off.
Do not proxy or expose these routes through a LAN host or tunnel.
Run the backend directly on the host. The API container from `docker-compose.yaml`
is not supported for connections: its Docker gateway is not a loopback peer, so
the connection routes return 403 even with enrollment disabled. This restriction
does not affect the separate n8n container used by the host backend.
Do not copy client secrets or OAuth responses into issues,
recordings, AI prompts, screenshots or committed files.

The trial container must match the Google binding's container. Live runs, if
later explicitly approved, must also refer to that container; resource IDs and
the processed label are still configured separately. No env-ID fallback occurs
for a disconnected managed app. Connecting Gmail and Sheets to different Google
accounts is supported; an account hint is only a suggestion.

## API contract for the dashboard

Requests that change connections must send the exact configured dashboard
Origin. The dashboard must use `credentials: "include"` for these requests.
Credentialed CORS permits that exact origin, with DELETE included.

| Request | Behavior |
| --- | --- |
| `GET /api/v1/connections` | Existing per-app `status` remains earlier-run evidence. Additive `grantStatus`: `unavailable`, `not_connected`, `granted`, `reconnect`; optional `account` is a display email. |
| `POST /api/v1/connections/{gmail\|sheets}/start` | Optional JSON `{accountHint}` or no body; returns `{authorizeUrl}` and an HttpOnly pending-flow cookie. GET on this path is still 405. |
| `GET /api/v1/connections/google/callback` | Validates and consumes cookie-bound state, exchanges the code using PKCE, verifies required granted scopes and Google userinfo, provisions an n8n credential, then redirects to `/library?connect=<app>&result=connected\|cancelled\|failed`. No tokens or codes are forwarded. |
| `DELETE /api/v1/connections/{gmail\|sheets}` | 204; removes only the app binding and invalidates its current evidence. It does not revoke the Google-wide grant or delete the stored n8n credential. |

Turning OAuth enrollment off does not disable Disconnect or remove saved
bindings. When a saved account exists, `grantStatus: unavailable` retains its
`account` so the Apps panel can offer Disconnect. Stored managed bindings still
take precedence over legacy env IDs; a tombstone prevents fallback.

A proven expired Gmail grant from preview, or an app-specific auth failure from
the trial, marks only that captured credential as `reconnect`. Unknown failures
do not guess which account expired. The update checks the credential ID and
container, so a late failure cannot downgrade a newly connected account.

`granted` means access was given and an encrypted credential was provisioned.
It does not prove a workflow currently works. A run still needs the selected
resource, approval and its own execution evidence. Reconnecting requests a new
grant and creates a new credential ID rather than changing a reference that an
already reserved run may use. A disconnected app keeps a tombstone; a pending
older callback cannot restore it. Already reserved/in-flight runs retain their
credential snapshot; Disconnect is not an emergency stop or Google revocation.

## Secret handling and failure behavior

- Authlib constructs PKCE and performs the token exchange. State expires after
  ten minutes and is atomically consumed once. Mongo stores state/browser hashes
  and binding versions, never tokens or the PKCE verifier.
- Tokens and the client secret are passed to `n8n import:credentials` through
  stdin, not command arguments or raw-token files. n8n encrypts them with its own
  key. Encrypted export verifies the unique credential ID/type; decrypted
  exports are never used. The managed resolver is shared by preview, trial,
  live reservation and connection evidence.
- A failed exchange/import or stale callback returns `failed`; it never marks
  the app as granted. A late race can leave an unused encrypted credential in
  n8n; review those manually after confirming that no run uses it.
  An auth-expiry update during sign-in also invalidates that pending binding
  version; retry sign-in rather than reusing the failed callback.
- Uvicorn callback access logs have their query removed. For real tests start
  Uvicorn with `--no-access-log` as well; do not enable HTTP debug tracing or
  proxy callback query logging. Connection responses use no-store/no-referrer.
- Disconnect removes only the current app binding. Revoking Google access is a
  separate owner action and may affect both apps when they share a Google grant.

## Compact verification

Offline/fake tests cover state replay/expiry, missing cookies, exact Origin,
partial scopes, cancelled/failed grants, CAS races, disconnect and resolver
fallback rules. A separate disposable, network-none n8n test uses invented
tokens to verify encrypted credential import. These are not real Google sign-in
evidence. When the matching backend/dashboard candidates pass review, the owner
can test sign-in and connection status; writing/marking/email still require
separate approval and live runs remain off.

References: [Google server-side OAuth](https://developers.google.com/identity/protocols/oauth2/web-server)
and [Google consent/test users](https://developers.google.com/workspace/guides/configure-oauth-consent).
