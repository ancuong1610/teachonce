# Contributing to TeachOnce

This document defines how the team sets up the project, divides work, changes code, reviews contributions, and protects credentials.

## Team setup

### 1. Accept the invitation

Open the GitHub invitation sent by the repository owner and accept it. Confirm that you can access the private repository:

<https://github.com/ancuong1610/teachonce>

### 2. Clone the repository

```bash
git clone https://github.com/ancuong1610/teachonce.git
cd teachonce
```

### 3. Read the project documentation

Before implementing a feature, read:

- [`README.md`](README.md) for the product overview.
- [`docs/product-requirements.md`](docs/product-requirements.md) for product behavior.
- [`docs/architecture.md`](docs/architecture.md) for the proposed system design.
- [`docs/mvp-backlog.md`](docs/mvp-backlog.md) for priorities and demo scope.

Application setup commands will be added after the frontend and backend frameworks have been selected and scaffolded.

## Development rules

1. Do not push directly to `main`.
2. Create one branch for each feature, fix, or documentation change.
3. Link the work to a GitHub Issue whenever possible.
4. Keep changes focused; avoid mixing unrelated features in one Pull Request.
5. Request a review from at least one other team member before merging.
6. Never commit credentials, personal data, or confidential company information.

## Development workflow

### 1. Update your local `main`

```bash
git checkout main
git pull origin main
```

### 2. Create a branch

```bash
git checkout -b feature/short-feature-name
```

Recommended branch names:

```text
feature/workflow-recorder
feature/goal-detection
feature/workflow-agent
feature/n8n-adapter
feature/visual-editor
feature/safe-test-run
fix/short-bug-description
docs/short-documentation-change
```

### 3. Commit your work

```bash
git add .
git commit -m "feat: implement workflow recorder"
```

Use clear commit prefixes:

| Prefix | Use |
|---|---|
| `feat:` | New functionality |
| `fix:` | Bug fix |
| `docs:` | Documentation only |
| `refactor:` | Code restructuring without new behavior |
| `test:` | Tests |
| `chore:` | Tooling and maintenance |

### 4. Push your branch

```bash
git push -u origin feature/short-feature-name
```

### 5. Open a Pull Request

Open a Pull Request from your branch into `main`. Include:

- What was changed.
- Why the change is needed.
- How another team member can test it.
- A screenshot or short recording for UI changes.
- Any known limitation or unfinished work.

## Pull Request checklist

- [ ] The feature matches the relevant requirement or GitHub Issue.
- [ ] The code runs on another team member's machine.
- [ ] No password, API key, token, or private company data is committed.
- [ ] New configuration values are documented in `.env.example`.
- [ ] Errors are understandable and do not expose sensitive information.
- [ ] The happy path has been tested.
- [ ] Important failure and cancellation paths have been considered.
- [ ] UI changes include visual evidence.
- [ ] Documentation has been updated when behavior changed.

## Environment and secrets

Create a local `.env` file for development. Never commit it.

When the corresponding integrations are implemented, `.env.example` should contain placeholders such as:

```env
N8N_BASE_URL=
N8N_API_KEY=
LLM_API_URL=
LLM_API_KEY=
DATABASE_URL=
```

Rules:

- Never share credentials in commits, Issues, Pull Requests, screenshots, or chat logs.
- Never give raw credentials to the AI workflow agent.
- Use test accounts and example data during the hackathon.
- Revoke and replace a credential immediately if it is committed accidentally.
- Ask another team member for help instead of attempting to hide a leaked credential by deleting only the latest commit.

## Recommended team ownership

| Area | Responsibilities |
|---|---|
| Frontend and recorder | Recording experience, phase review, and simple workflow view |
| Backend and data | API, persistence, authentication, and credential references |
| AI agents | Goal detection, clarification, workflow generation, and chat editing |
| n8n and testing | n8n adapter, workflow validation, safe test run, and demo integration |

Ownership does not prevent collaboration. It identifies the first reviewer and contact person for each area.

## Shared workflow specification

The recorder, visual editor, AI agents, and n8n adapter must communicate through one shared, versioned workflow specification. A minimal example is:

```json
{
  "name": "Process daily sales report",
  "goal": "Update the team report when a valid email attachment arrives",
  "trigger": {
    "type": "email_received"
  },
  "steps": [
    {
      "type": "read_attachment",
      "source": "outlook"
    },
    {
      "type": "remove_duplicates",
      "field": "order_id"
    },
    {
      "type": "update_spreadsheet",
      "requiresApproval": true
    }
  ]
}
```

Agree on this contract before building modules independently. Discuss and document any breaking schema change in its Pull Request.

## MVP demo path

Complete one end-to-end workflow before adding more connectors or templates:

```text
Receive email
  -> extract spreadsheet attachment
  -> validate rows
  -> detect duplicates
  -> preview planned changes
  -> request approval
  -> update the target spreadsheet
  -> send a completion notification
```

## Merge requirements

A Pull Request is ready to merge when:

- The acceptance criteria are satisfied.
- The author has tested the change.
- At least one teammate has reviewed it.
- Review comments have been resolved.
- The branch does not contain credentials or sensitive data.
- The change does not break the agreed MVP demo path.

