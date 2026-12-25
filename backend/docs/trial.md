# Running a real trial in your existing n8n

**Try it** imports and runs a confirmed workflow in the n8n you already run
(supported versions: 2.36.7 and 2.38.7, listed in
`ai/src/teachonce_ai/n8n_versions.py`; the version is read from the container),
against the Gmail search you confirmed and a test Google Sheet or Excel Online
workbook. The trial reads real emails that match that search, at most 5. It
changes no labels, sends no email and saves no run data; it writes real rows
only to the configured test spreadsheet.
TeachOnce never starts, stops or removes your n8n.

The Sheets flow now starts with a **preview**, before confirming this test.
Preview runs only the manual trigger, Gmail search and field mapping; it does
not read or write the sheet. It returns one email and its mapped row, stores
neither, and does not send their content to a model. A successful preview is
not proof that the sheet exists or can be written. The subsequent Sheets test
skips rows already present using the selected non-Amount fields; preview does
not perform this duplicate check.

> The back end runs on the host and calls `docker exec` on your container. Do
> not put real credentials in any repository file.

## 1. Your n8n

For a separate networked n8n with its own storage, follow the
[networked n8n setup](networked-n8n.md). You can also use an existing networked
container. It must be a supported version; any other version is refused. If your
container has no `GENERIC_TIMEZONE`, the trial workflow carries its own timezone
(`TEACHONCE_TRIAL_TIMEZONE`, default `Europe/Berlin`).

## 2. Sign-ins

You need a Gmail credential and either a Google Sheets or Microsoft Excel
credential in n8n. Reuse existing credentials if you have them. Otherwise add
them (**Credentials -> Add credential**) with this **OAuth redirect
URI** in Google Cloud Console / Microsoft Entra ID:

```text
http://localhost:5678/rest/oauth2-credential/callback
```

Before creating Google credentials, use your own Google Cloud project and
enable **Gmail API** and **Google Sheets API** in its API Library. Configure
the OAuth consent screen; for an External app in Testing, add the test Google
account under **Google Auth platform → Audience → Test users**. Create a
Web application OAuth client with the redirect URI above, then enter its
client ID and secret only in n8n. See Google's
[project/API setup](https://developers.google.com/workspace/guides/create-project)
and [consent/test-user setup](https://developers.google.com/workspace/guides/configure-oauth-consent).

### Gmail (`gmailOAuth2`)

In n8n, go to **Credentials -> Add credential -> Gmail OAuth2 API**.

Default scopes requested by n8n 2.38 (`GmailOAuth2Api.credentials.js`):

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

### Google Sheets (`googleSheetsOAuth2Api`)

In n8n, add a **Google Sheets OAuth2 API** credential and sign in with a test
Google account. Follow [Google Sheets mode](#google-sheets-mode) below for its
test spreadsheet and environment variables.

### Microsoft Excel (`microsoftExcelOAuth2Api`)

In n8n, go to **Credentials -> Add credential -> Microsoft Excel OAuth2 API**.

Default scopes requested by n8n 2.38
(`MicrosoftExcelOAuth2Api.credentials.js`):

- `openid`
- `offline_access`
- `Files.ReadWrite`

`Files.ReadWrite` is already the smallest delegated scope required to append
rows to an Excel Online workbook via Microsoft Graph. Save and complete the
Microsoft sign-in flow with a **test Microsoft account**.

## 3. Create the Gmail label

In your test Gmail account, create a label named:

```text
teachonce-processed
```

(The trial disables the "mark as handled" node, so this label is not modified
during a trial, but the workflow configuration still references its ID.)

## 4. Create the test spreadsheet

Choose Google Sheets or Excel Online. For Google Sheets, follow
[Google Sheets mode](#google-sheets-mode) below. For Excel Online, use your
test OneDrive / Excel Online account:

1. Create a new workbook (for example `teachonce-trial-invoices.xlsx`).
2. Rename a worksheet tab to `Invoices`.
3. Add these exact column headers in row 1:
   - `From`
   - `Subject`
   - `Received`

## 5. Find each ID

Store **connection and destination IDs only** — never copy OAuth tokens, client
secrets, or passwords into the back end environment. The Excel IDs below apply
only in Excel mode; Sheets IDs are listed in
[Google Sheets mode](#google-sheets-mode).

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

## 6. Environment and back end

The example below uses Excel Online (the default). For Google Sheets, replace
the Excel destination and credential variables with the block in
[Google Sheets mode](#google-sheets-mode); keep the provider settings.

```bash
export TEACHONCE_DRAFT_PROVIDER=ai
export OPENROUTER_API_KEY="your-key"
export TEACHONCE_PLAN_MODEL="your-model"

# No default: set it to your container, e.g. the name shown by `docker ps`.
export TEACHONCE_TRIAL_CONTAINER_NAME="<your-n8n-container>"
export TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID="<gmail-credential-id>"
export TEACHONCE_TRIAL_EXCEL_CREDENTIAL_ID="<excel-credential-id>"
export TEACHONCE_TRIAL_WORKBOOK_ID="<workbook-id>"
export TEACHONCE_TRIAL_WORKSHEET_ID="<worksheet-id>"
export TEACHONCE_TRIAL_LABEL_ID="<label-id>"

# Optional
export TEACHONCE_TRIAL_TIMEZONE=Europe/Berlin   # IANA name, validated
export TEACHONCE_TRIAL_TIMEOUT_SECONDS=120      # minimum 30
# TEACHONCE_DRAFT_TIMEOUT_SECONDS (default 600) must exceed
# 3 * 30s setup and verification + 2 * trial timeout + 30s cleanup.
```

The container name, Gmail credential ID and label ID are required in both
modes. Excel also requires its credential, workbook and worksheet IDs; Sheets
requires its credential and spreadsheet IDs, with sheet name defaulting to
`Invoices`. If any required setting is missing, a trial returns
`trial_not_configured` and the draft stays retryable. Start the back end from
`backend/`:

```bash
PYTHONPATH=.:../ai/src poetry run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 7. What the runner enforces

- the workflow is named `TeachOnce trial <date time>` and gets a fresh
  `trial_<24 hex>` id; only that id is imported and executed. No other workflow
  is changed, activated or deleted
- `active` is `false`; manual trigger only; only known node types
- settings `saveDataSuccessExecution` and `saveDataErrorExecution` are `"none"`,
  `saveManualExecutions` and `saveExecutionProgress` are `false`, so email
  content stays out of your n8n history; a trial workflow without them is
  refused. `settings.timezone` is set from `TEACHONCE_TRIAL_TIMEZONE`
- Gmail search is capped at 5 messages; label and summary-email nodes are
  disabled; append must match the configured Excel workbook and worksheet or
  Google spreadsheet and sheet name
- credentials are limited to the two configured credential IDs
- after import, the runner exports the saved inactive workflow and verifies its
  credential types and IDs, destinations, and execution settings before running it
- `import:workflow` and `execute` run under `timeout -k 5` with an inner limit
  below the host timeout; exit codes 124, 137 and 143 count as a timeout
- `n8n execute` gets its own broker port
  (`docker exec -e N8N_RUNNERS_BROKER_PORT=5690 ...`) because your running n8n
  holds 5679; an "already in use" message is an unconfirmed failure
- the JSON result is found in stdout after plain leading lines; success needs
  `finished: true`, `status: "success"` and every node run successful
- one trial at a time per container; raw n8n errors, email contents and IDs
  are never returned or logged

## Google Sheets mode

Set `TEACHONCE_SPREADSHEET=sheets` to target Google Sheets instead of Excel
Online (default is `excel`).

1. In n8n, add a **Google Sheets OAuth2 API** credential (`googleSheetsOAuth2Api`)
   and copy its ID.
2. Create a test Google Sheet with a tab named `Invoices` (or your chosen name)
   and exact headers in row 1: `From`, `Subject`, `Received`.
   If the workflow also selects `Amount`, add that exact header manually.
   TeachOnce never adds or changes headers: if one of the chosen columns is
   missing, nothing is appended. Values are written as plain text (`Received`
   looks like `2026-12-23 14:05`, so it still sorts in time order).
3. Copy the spreadsheet ID from the sheet URL (`/spreadsheets/d/<id>/edit`).
4. Set these variables (Excel variables are not required in sheets mode):

```bash
export TEACHONCE_SPREADSHEET=sheets
export TEACHONCE_TRIAL_CONTAINER_NAME="<your-n8n-container>"
export TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID="<gmail-credential-id>"
export TEACHONCE_TRIAL_SHEETS_CREDENTIAL_ID="<sheets-credential-id>"
export TEACHONCE_TRIAL_SPREADSHEET_ID="<spreadsheet-id>"
export TEACHONCE_TRIAL_SHEET_NAME="Invoices"   # default
export TEACHONCE_TRIAL_LABEL_ID="<label-id>"
```

For live runs in sheets mode, also set `TEACHONCE_LIVE_RUN_SHEETS_CREDENTIAL_ID`,
`TEACHONCE_LIVE_RUN_SPREADSHEET_ID`, and `TEACHONCE_LIVE_RUN_SHEET_NAME`
(default `Invoices`). Drafts created in one mode cannot be run in the other.

## 8. Clean up afterwards

Each trial leaves one inactive workflow named `TeachOnce trial ...` in your n8n
(the CLI has no safe delete). Open **Workflows**, search `TeachOnce trial`, and
delete them from the n8n UI; nothing else needs to change.

Optionally revoke the app access in your Google and Microsoft test accounts,
delete the test spreadsheet and `teachonce-processed` label, and unset the
`TEACHONCE_TRIAL_*` variables.
