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
├── CONTRIBUTING.md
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

## Local RAG demo

The demo indexes the n8n workflow dataset in `vendor/n8n-workflows` and searches it with a Vietnamese natural-language query.

```powershell
git submodule update --init --recursive
.\backend\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d
.\backend\.venv\Scripts\python.exe scripts\ingest_workflows.py
```

Start the API in a second terminal:

```powershell
.\backend\.venv\Scripts\python.exe -m uvicorn rag.api:app --port 8000
```

Then search in another terminal:

```powershell
Invoke-RestMethod -Method POST -Uri http://localhost:8000/rag/search -ContentType application/json -Body '{"query":"Lấy file đính kèm từ Gmail rồi ghi dữ liệu vào Google Sheets","integrations":["gmail","google_sheets"],"limit":3}'
```

The response lists matching workflows with a semantic `score`, metadata, and the original `raw_ref` path.

### One-shot implementation prompt

> Build a local RAG demo for TeachOnce that loads the n8n workflows from `vendor/n8n-workflows`, preserves the source JSON files, derives searchable metadata from each workflow, creates local `intfloat/multilingual-e5-small` embeddings, stores 384-dimensional vectors and metadata in a Qdrant Docker collection named `workflows`, exposes `POST /rag/search` with Vietnamese natural-language queries and optional integration filters, provides Swagger documentation at `/docs`, and includes tests plus PowerShell commands to ingest the dataset and verify that the most relevant workflow is returned first.

## Contributing

Team setup, branch rules, commit conventions, Pull Request requirements, security rules, and the shared workflow contract are documented separately in [`CONTRIBUTING.md`](CONTRIBUTING.md).

Read the contribution guide before making your first code change. Do not push directly to `main`.

## Hackathon success criteria

The MVP is successful when a non-technical user can record one supported task, confirm the interpreted steps, generate an n8n workflow, test it safely, and edit it by chat without seeing technical node configuration.
