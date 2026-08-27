# TeachOnce

**Show the task once. Automate it from then on.**

TeachOnce helps non-technical employees turn repetitive work into safe, editable n8n workflows. A user records a task, confirms the goal and business rules, tests the generated workflow without affecting production systems, and then activates it.

## Problem

Companies still perform many repetitive tasks manually: checking email, downloading attachments, updating spreadsheets, collecting market information, preparing reports, and moving data between systems.

n8n can automate these tasks, but building workflows still requires knowledge of nodes, APIs, credentials, triggers, and data mapping. TeachOnce adds a human-friendly AI layer above n8n so users can demonstrate a task instead of describing its technical implementation.

## Core experience

1. **Record** a repetitive task.
2. **Review** the steps understood by AI.
3. **Clarify** the goal, schedule, conditions, and exceptions.
4. **Generate** an n8n workflow through a specialized workflow agent.
5. **Edit** it visually or by chatting with the editor agent.
6. **Test** it in a safe preview without changing production data.
7. **Activate and manage** schedules, sharing, history, and later edits.

## Main features

| Feature | Description | MVP |
|---|---|:---:|
| Workflow recording | Capture the steps a user performs and turn them into structured actions | Yes |
| Goal detection | Identify what the user wants to achieve and ask for missing rules | Yes |
| Happy-path phases | Divide the recorded task into understandable business phases | Yes |
| Credential manager | Connect company and third-party services without exposing secrets to AI | Yes |
| AI workflow generator | Generate an n8n workflow from the confirmed process | Yes |
| Visual workflow editor | Present business actions instead of technical n8n nodes | Yes |
| Editor agent | Modify the workflow through natural-language instructions | Yes |
| Safe test run | Preview inputs, outputs, and planned actions without affecting production | Yes |
| Workflow management | Activate, pause, schedule, share, and edit workflows | Yes |
| Workflow templates | Start quickly from common automation patterns | Yes |
| Version snapshots | Save revisions for debugging and rollback | Later |

## Example

The user demonstrates this task:

> Open Outlook, find the newest daily report, download the Excel attachment, remove duplicate rows, update the team spreadsheet, and notify the manager.

TeachOnce produces this workflow:

> When a daily report arrives → validate the sender and attachment → extract the spreadsheet data → remove duplicates → preview the changes → update the team spreadsheet → send a notification.

## Safety principles

- AI never receives raw passwords or access tokens.
- Sensitive values are redacted during recording.
- New workflows start in test mode.
- Destructive or external actions require explicit approval.
- Every workflow has an owner, execution history, and audit trail.
- Users can inspect the exact input, output, and planned side effects.

## Repository structure

```text
teachonce/
├── docs/
│   ├── architecture.md
│   ├── mvp-backlog.md
│   └── product-requirements.md
├── .gitignore
└── README.md
```

## Proposed technology

- **Automation engine:** self-hosted n8n
- **Agent orchestration:** LangGraph
- **AI integrations:** LangChain
- **Language model:** configurable Llama/GLM-compatible provider
- **Application:** web interface plus recording component
- **Security:** encrypted credentials, scoped access, redaction, approvals, and audit logs

## Team setup

### 1. Accept the invitation

Open the GitHub invitation sent by the repository owner and accept it. After accepting, confirm that you can open the private repository:

<https://github.com/Nauq2001/teachonce>

### 2. Clone the repository

```bash
git clone https://github.com/Nauq2001/teachonce.git
cd teachonce
```

### 3. Check the project documentation

Before implementing a feature, read:

- [`docs/product-requirements.md`](docs/product-requirements.md) for product behavior.
- [`docs/architecture.md`](docs/architecture.md) for the proposed system design.
- [`docs/mvp-backlog.md`](docs/mvp-backlog.md) for priorities and demo scope.

The application setup commands will be added after the team has selected and scaffolded the frontend and backend frameworks.

## Development workflow

Do not develop directly on `main`. Create one branch for each feature or fix.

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

At least one other team member should review the Pull Request before it is merged.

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

Agree on this contract before building modules independently. Any breaking schema change must be discussed and documented in its Pull Request.

## MVP demo path

The team should first complete one end-to-end workflow:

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

Build this vertical slice before adding more connectors or automation templates.

## Hackathon success criteria

The MVP is successful when a non-technical user can record one supported task, confirm the interpreted steps, generate an n8n workflow, test it safely, and edit it by chat without seeing technical node configuration.
