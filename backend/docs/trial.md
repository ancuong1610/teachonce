# Running a real trial in TeachOnce-hosted n8n

This guide sets up a dedicated local n8n instance (`teachonce-trial-n8n`) so
**Try it** executes a confirmed workflow against a test Gmail label and a test
Excel workbook.

> **Important:** The TeachOnce **back end runs on the host** for trials so it
> can invoke `docker exec` against `teachonce-trial-n8n`. Do not put real
> credentials or secrets in any compose file or repository file.

This setup uses project `teachonce-trial`, container `teachonce-trial-n8n`,
volume `trial_data`, and port `127.0.0.1:5688`. It does **not** collide with
the offline lab (`teachonce-lab`, container `n8n`, port `5678`).

## 1. Start and stop n8n

From the repository root:

```bash
# Optional: override timezone (defaults to Europe/Berlin)
export GENERIC_TIMEZONE=Europe/Berlin

docker compose -f docker-compose.trial.yaml up -d --wait
```

To stop without deleting your n8n account or credentials:

```bash
docker compose -f docker-compose.trial.yaml down
```

## 2. Create the owner account in n8n

1. Open `http://localhost:5688` in your browser.
2. Complete the first-time owner setup form with a local email and strong
   password.
3. Skip any optional survey or telemetry prompts (diagnostics and version
   notifications are disabled in Compose).

## 3. Create Google and Microsoft sign-ins

Use this exact **OAuth redirect URI** in both Google Cloud Console and
Microsoft Entra ID:

```text
http://localhost:5688/rest/oauth2-credential/callback
```

### Gmail (`gmailOAuth2`)

In n8n, go to **Credentials -> Add credential -> Gmail OAuth2 API**.

Default scopes requested by n8n 2.38.2 (`GmailOAuth2Api.credentials.js`):

- `https://www.googleapis.com/auth/gmail.labels`
- `https://www.googleapis.com/auth/gmail.addons.current.action.compose`
- `https://www.googleapis.com/auth/gmail.addons.current.message.action`
- `https://mail.google.com/`
- `https://www.googleapis.com/auth/gmail.modify`
- `https://www.googleapis.com/auth/gmail.compose`

Smallest scopes using **Custom Scopes** in n8n:

- **Trial only** (search is read-only; marking and summary email are disabled
  during the trial): `https://www.googleapis.com/auth/gmail.readonly`
- **After approval** (search + add label + send summary email):
  `https://www.googleapis.com/auth/gmail.modify`

Save and complete the Google sign-in flow with a **test Gmail account**.

### Microsoft Excel (`microsoftExcelOAuth2Api`)

In n8n, go to **Credentials -> Add credential -> Microsoft Excel OAuth2 API**.

Default scopes requested by n8n 2.38.2
(`MicrosoftExcelOAuth2Api.credentials.js`):

- `openid`
- `offline_access`
- `Files.ReadWrite`

`Files.ReadWrite` is already the smallest delegated scope required to append
rows to an Excel Online workbook via Microsoft Graph. Save and complete the
Microsoft sign-in flow with a **test Microsoft account**.

## 4. Create the Gmail label

In your test Gmail account, create a label named:

```text
teachonce-processed
```

(The trial disables the "mark as handled" node, so this label is not modified
during a trial, but the workflow configuration still references its ID.)

## 5. Create the test Excel workbook

In your test OneDrive / Excel Online account:

1. Create a new workbook (for example `teachonce-trial-invoices.xlsx`).
2. Rename a worksheet tab to `Invoices`.
3. Add these exact column headers in row 1:
   - `From`
   - `Subject`
   - `Received`

## 6. Find each ID

Store **IDs only** — never copy tokens, client secrets, or passwords into the
back end environment.

- **Gmail credential ID (`TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID`)**: Open the
  Gmail credential in n8n and copy the ID from the end of the browser address
  bar.
- **Excel credential ID (`TEACHONCE_TRIAL_EXCEL_CREDENTIAL_ID`)**: Same as
  above for the Microsoft Excel credential.
- **Workbook ID (`TEACHONCE_TRIAL_WORKBOOK_ID`)**: Use Microsoft Graph Explorer
  (`GET /me/drive/root:/teachonce-trial-invoices.xlsx`) and copy `id`, or select
  the workbook in a throwaway n8n Excel node in "By ID" mode and copy the ID.
- **Worksheet ID (`TEACHONCE_TRIAL_WORKSHEET_ID`)**: Use Microsoft Graph
  Explorer (`GET /me/drive/items/{workbook-id}/workbook/worksheets`) and copy
  the `id` of the `Invoices` sheet (or inspect the "By ID" value in n8n).
- **Gmail label ID (`TEACHONCE_TRIAL_LABEL_ID`)**: Use the Gmail API explorer
  (`GET /gmail/v1/users/me/labels`) and copy the `id` for `teachonce-processed`
  (looks like `Label_123`).

## 7. Set environment variables and run the back end on the host

```bash
export TEACHONCE_DRAFT_PROVIDER=ai
export OPENROUTER_API_KEY="your-key"
export TEACHONCE_PLAN_MODEL="your-model"

export TEACHONCE_TRIAL_CONTAINER_NAME=teachonce-trial-n8n
export TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID="<gmail-credential-id>"
export TEACHONCE_TRIAL_EXCEL_CREDENTIAL_ID="<excel-credential-id>"
export TEACHONCE_TRIAL_WORKBOOK_ID="<workbook-id>"
export TEACHONCE_TRIAL_WORKSHEET_ID="<worksheet-id>"
export TEACHONCE_TRIAL_LABEL_ID="<label-id>"

# Optional (defaults to 120 seconds; minimum 30 seconds)
# TEACHONCE_DRAFT_TIMEOUT_SECONDS (default 600) must exceed the longest possible trial
# (2 * 30s setup + 2 * TEACHONCE_TRIAL_TIMEOUT_SECONDS + 30s cleanup).
export TEACHONCE_TRIAL_TIMEOUT_SECONDS=120
```

If any of the six `TEACHONCE_TRIAL_*` ID/name variables is missing, starting a
trial returns `trial_not_configured` and leaves the draft retryable.

Start the back end on the host (from `backend/`):

```bash
PYTHONPATH=.:../ai/src poetry run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

When a trial runs, the runner automatically enforces before import:

- `active` is `false`
- trigger is `n8n-nodes-base.manualTrigger` only
- Gmail search `returnAll` is `false` and `limit` is lowered to `5`
- nodes with `continueOnFail` or `onError` other than `"stopWorkflow"` are refused
- the trial **skips Gmail labels (`addLabels`) and the summary email (`send`)**
  (both nodes are disabled)
- every Gmail node is allowlisted to `getAll`, or disabled `addLabels`/`send`
- every Excel node is allowlisted to `worksheet`/`append` matching both
  `TEACHONCE_TRIAL_WORKBOOK_ID` and `TEACHONCE_TRIAL_WORKSHEET_ID`
- node credentials are allowlisted to `TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID` and
  `TEACHONCE_TRIAL_EXCEL_CREDENTIAL_ID` only
- only known node types are allowed
- a trial only counts as succeeded when `finished` is `true`, `status` is
  `"success"`, every node run has `executionStatus` `"success"`, and expected
  output proof is present; missing values count as unconfirmed
- each trial uses a fresh unique `trial_<24 hex>` workflow ID so a failed import
  can never run an older workflow; n8n 2.38.7's CLI has no safe command to
  delete a workflow, so inactive trial workflows stay in the dedicated trial
  database until you delete the volume below
- `import:workflow` and `execute` run under the container's `timeout -k 5`
  command (assuming the `n8nio/n8n:2.38.7` Alpine image provides `timeout` with
  `-k`) with an inner limit plus kill grace strictly below the host timeout
  (minimum 30 seconds), and the container lock is held until it returns
- execution data saving is disabled in `docker-compose.trial.yaml`
  (`EXECUTIONS_DATA_SAVE_ON_SUCCESS=none`, `EXECUTIONS_DATA_SAVE_ON_ERROR=none`,
  `EXECUTIONS_DATA_SAVE_MANUAL_EXECUTIONS=false`,
  `EXECUTIONS_DATA_SAVE_ON_PROGRESS=false`) so email content is not stored in
  the trial n8n database
- one trial runs at a time per container, and a draft already testing cannot
  start another
- raw n8n error text, email contents, and IDs are never returned to the user or
  logged

## 8. Remove everything afterwards

```bash
# Stop and delete the n8n container, network, and stored credentials volume
docker compose -f docker-compose.trial.yaml down -v
```

Then:

1. Revoke the app access in your Google and Microsoft test accounts.
2. Delete the OAuth client registrations if you no longer need them.
3. Delete the test Excel workbook and `teachonce-processed` Gmail label.
4. Unset the `TEACHONCE_TRIAL_*` environment variables in your shell.
