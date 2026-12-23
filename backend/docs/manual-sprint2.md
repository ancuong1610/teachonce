# Sprint 2 manual check

Use the reviewed sprint-2 candidate. The local walkthrough below uses the
explicit simulated provider and invented data. It checks the screens and API
states without calling Gmail, Excel or an AI model. Simulated trial success
does not verify a real account connection.

## Start locally on Windows

From the repository root, start the dedicated development database.

```powershell
docker compose -p teachonce-sprint2-manual up -d mongodb
```

In a backend terminal with the documented Python dependencies installed,
run the following commands.

```powershell
Set-Location backend
$env:MONGODB_URI='mongodb://admin:password@localhost:27017/?authSource=admin'
$env:TEACHONCE_DRAFT_PROVIDER='simulated'
$env:TEACHONCE_LIVE_RUN_ENABLED='false'
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal at the repository root, run `npm ci` and
`npm run dev:dashboard -- --host localhost`. The dashboard uses port 5173.
Keep the same database project name when stopping it. Do not remove volumes
that contain recordings you want to keep.

## Walk through the screens

Run the seed command from the repository root and open its printed link.
Each invocation creates one new invented recording.

```powershell
backend/.venv/Scripts/python backend/scripts/seed_manual_check.py
```

1. The draft asks how to handle duplicates. Confirm an answer and check the
   plain-language steps. Refresh the page and check that the draft persists.
2. Press Try it explicitly. The simulated result should be visibly identified
   as simulated. Only after it succeeds should approval be available.
3. Approve. Run now should report unavailable because live execution is off.
   There should be no successful live run in history.
4. Try to enable a daily schedule. Without live setup it must report
   unavailable. Saving a disabled schedule should preserve its local time
   and timezone after refresh.
5. Account status must not become connected from the simulated trial.
6. Ask for a change, for example "leave out the date column". This provider
   returns a canned column-change proposal so you can test the interaction.
   Confirm it, try it and approve the new draft. Check that the old draft
   becomes replaced and points to the new one. Refresh both pages.

The simulated provider does not verify how a real AI interprets your exact
words, provider API access, real run history or actual scheduled execution.
For those checks, use the AI setup in
[trial.md](trial.md) and [runs.md](runs.md), with dedicated test accounts.

## Before merge

Check the PR's verification results and any unresolved review findings.
Confirm the tested commit matches the candidate. A real trial must still
prove the correct destination, counts, repeat-run behavior and failure
notification. Keep real runs disabled until the owner explicitly approves
that test. Never paste account contents or credentials into the PR.
