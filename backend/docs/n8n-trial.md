# Local Gmail to Excel trial

This trial is a manually run n8n workflow for a dedicated team Gmail mailbox and a dedicated Microsoft 365 test workbook. It reads up to ten labeled messages, accepts only the synthetic invoice subject format, and prepares two columns for Excel. The template imports unpublished and its Excel write node starts disabled. Confirm the test inputs and destination before enabling the write node for a single manual run. Keep the workflow unpublished throughout.

## Start the isolated runtime

From the repository root, run:

```powershell
docker compose -f docker-compose.trial.yaml up -d
Invoke-RestMethod http://localhost:5688/healthz/readiness
```

Open [the trial n8n editor](http://localhost:5688/) locally in Chrome or Edge and create its owner account in the private UI. The compose project `teachonce-trial` uses its own bridge network and `teachonce-trial_trial-data` volume. The runtime binds to `127.0.0.1:5688` and uses Docker's standard outbound networking for OAuth and calls to Gmail and Microsoft Graph. The bridge permits outbound traffic and does not provide domain-level filtering. Only the manual trigger, Gmail, Filter, Edit Fields, and Microsoft Excel nodes are loaded. This is a node-type allowlist and an owner can still edit allowed node operations. Use only a trusted local owner and the dedicated accounts described below.

This volume contains the trial database and n8n-generated credential encryption key. Keep it private. Running `docker compose -f docker-compose.trial.yaml down` stops the trial and preserves its data for the next start. The compose file disables execution payload retention for manual, successful, failed, and in-progress runs. While examining a manual preview, keep the n8n editor private and leave node data unpinned.

## Prepare the isolated test inputs

1. In a dedicated team test Gmail mailbox, make a label named `teachonce-trial-invoices`. Prepare two synthetic messages with subjects `TeachOnce Trial Invoice INV-0001` and `TeachOnce Trial Invoice INV-0002`. Apply the label to both. Use invented content only. An unlabeled message with a matching subject and a labeled message with a different subject make useful negative fixtures.
2. In the dedicated Microsoft 365 work or school test account's OneDrive, create an empty `TeachOnce Invoice Trial.xlsx`. Name the sheet `Invoices`, put `message_id` in A1 and `invoice_ref` in B1, and reserve the sheet for this trial. Put no other data or formulas on it. Use one operator and wait for each manual run to finish before starting another run or editing the workbook. The Excel upsert reads the worksheet and then writes to it.

## Authorize in the private n8n UI

Register OAuth clients for those test accounts. For both, use the Web redirect URI shown by the n8n credential dialog, `http://localhost:5688/rest/oauth2-credential/callback`. Use the same `localhost` hostname in the browser so the callback can return to the local editor. Enter client IDs and secrets directly in the n8n credential editor and keep them separate from TeachOnce, Git, chat, screenshots, and workflow exports.

- **Google**. Enable the Gmail API in the trial Google Cloud project, configure its OAuth consent screen and select the dedicated Gmail address as a test user when using an external app in Testing. Create a Web application OAuth client. In n8n, create a **Gmail OAuth2 API** credential and enable **Custom Scopes** before connecting. Set **Enabled Scopes** to exactly `https://www.googleapis.com/auth/gmail.readonly`. Verify the consent dialog requests read-only access for the test account. Gmail grants account-wide read access and the workflow query narrows which messages it fetches.
- **Microsoft**. Register a Web application in the test Microsoft Entra tenant. Grant the Microsoft Graph delegated permission `Files.ReadWrite` and obtain consent according to that tenant's settings. In n8n, create a **Microsoft Excel OAuth2 API** credential with its default `openid offline_access Files.ReadWrite` scopes and the app's client secret. For a single-tenant app, replace `common` with the test tenant ID in both the Authorization URL and Access Token URL. Authorize the dedicated work or school test account. The permission covers the signed-in user's files, so use a test account without production access.

## Import, preview, and verify

1. In the trial n8n editor use **Import from File** and select [`example/n8n-invoice-trial.json`](example/n8n-invoice-trial.json). Verify the only trigger is manual, the workflow is unpublished, the Excel node is disabled, and the workbook and worksheet are empty. No credentials are embedded in the template. Attach only the dedicated Gmail OAuth credential to the Gmail node.
2. When the test input has been confirmed, click **Execute workflow** with the Excel node still disabled. Inspect **Build the two-column trial row** to confirm the two labeled synthetic invoices are present and the negative fixtures are absent. A row is `gmail:<Gmail message ID>` and `INV-0001`, for example. The prefix keeps the identifier as exact text in Excel. The Gmail node requests simplified metadata, which may display a snippet and headers in the private live preview. Only the prefixed ID and validated invoice reference pass to Excel.
3. Confirm the isolated destination with the person authorizing the trial. Attach the dedicated Excel credential, choose **TeachOnce Invoice Trial.xlsx** and worksheet **Invoices**, and verify **Append or Update Sheet**, **Auto-Map Input Data to Columns**, and `message_id` as the match key. Enable the Excel node and execute manually once. Verify the two rows in the test worksheet and verify that the negative fixtures produced no rows. Execute one more time with the same test data and verify the row count stays at two and both message IDs are unique.
4. Disable the Excel node again, save the unpublished workflow, and record only the fixture counts and outcome. The template has no scheduled or event-triggered execution and no email send or mailbox mutation operation. Treat a connected trial with a real test workbook as a test write and require explicit confirmation before repeating it.

## Credential-free checks

```powershell
docker compose -f docker-compose.trial.yaml config --quiet
node --test backend/tests/n8n-invoice-trial.test.mjs
```

The local tests check the inactive topology, disabled and unconfigured Excel destination, Gmail query, fixture filter, and exact two-column mapping. An isolated n8n import can verify the node types and unpublished state before OAuth. The provider-side write and idempotent rerun require the dedicated test accounts and explicit confirmation above.
