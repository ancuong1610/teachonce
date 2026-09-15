# RAG Data Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local, manually testable RAG pipeline that indexes the 2,075 n8n workflows from the submodule and exposes semantic search in Vietnamese.

**Architecture:** `scripts/ingest_workflows.py` reads the submodule and uses functions in `rag/service.py` to turn each workflow into a small Qdrant payload and E5 embedding. `rag/api.py` exposes a FastAPI search route that uses the same E5 model and Qdrant collection. The raw source remains in `vendor/n8n-workflows`.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, Qdrant Docker and qdrant-client, sentence-transformers with `intfloat/multilingual-e5-small`, pytest.

---

## File structure

| File | Responsibility |
| --- | --- |
| `requirements.txt` | Runtime and test dependencies. |
| `docker-compose.yml` | Local persistent Qdrant service on port 6333. |
| `rag/service.py` | Parse n8n JSON, build retrieval text, ingest and search Qdrant. |
| `rag/api.py` | `POST /rag/search` FastAPI route. |
| `scripts/ingest_workflows.py` | Command-line ingestion entry point. |
| `tests/test_service.py` | Metadata and retrieval-text tests without model or Docker. |
| `tests/test_api.py` | API contract tests with fake search function. |

### Task 1: Local runtime contract

**Files:**
- Create: `requirements.txt`
- Create: `docker-compose.yml`

- [ ] **Step 1: Create dependency file**

```text
fastapi
uvicorn[standard]
qdrant-client
sentence-transformers
pytest
httpx
```

- [ ] **Step 2: Create a persistent local Qdrant service**

```yaml
services:
  qdrant:
    image: qdrant/qdrant:latest
    ports:
      - "6333:6333"
    volumes:
      - qdrant_storage:/qdrant/storage

volumes:
  qdrant_storage:
```

- [ ] **Step 3: Install and start dependencies**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d
```

Expected: pip exits with code 0 and `http://localhost:6333/dashboard` opens.

- [ ] **Step 4: Commit**

```powershell
git add requirements.txt docker-compose.yml
git commit -m "chore: add local RAG runtime"
```

### Task 2: Workflow metadata extraction

**Files:**
- Create: `tests/test_service.py`
- Create: `rag/__init__.py`
- Create: `rag/service.py`

- [ ] **Step 1: Write a failing metadata test**

```python
from rag.service import workflow_payload


def test_workflow_payload_uses_name_nodes_and_source_path():
    workflow = {
        "name": "Gmail to Sheets",
        "description": "Append attachment rows to a spreadsheet.",
        "nodes": [
            {"name": "Gmail Trigger", "type": "n8n-nodes-base.gmailTrigger"},
            {"name": "Sheets", "type": "n8n-nodes-base.googleSheets"},
        ],
    }

    payload = workflow_payload(workflow, "vendor/n8n-workflows/workflows/demo.json")

    assert payload == {
        "name": "Gmail to Sheets",
        "description": "Append attachment rows to a spreadsheet.",
        "trigger": "gmail_trigger",
        "integrations": ["gmail", "google_sheets"],
        "node_count": 2,
        "raw_ref": "vendor/n8n-workflows/workflows/demo.json",
    }
```

- [ ] **Step 2: Verify the test fails because the module does not exist**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/test_service.py -q
```

Expected: FAIL with `ModuleNotFoundError: No module named 'rag'`.

- [ ] **Step 3: Implement the smallest parser**

`rag/service.py` defines `workflow_payload(workflow, raw_ref)`. It reads top-level `name` and `description`; derives names from the final segment of each node `type` by converting camel case to snake case; removes the final `_trigger` from integration names; selects the first original name ending in `_trigger` as `trigger`; sorts and deduplicates integrations; and uses `len(nodes)` for `node_count`.

- [ ] **Step 4: Verify metadata extraction passes**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/test_service.py -q
```

Expected: `1 passed`.

- [ ] **Step 5: Commit**

```powershell
git add rag tests/test_service.py
git commit -m "feat: extract workflow retrieval metadata"
```

### Task 3: Ingest submodule workflows into Qdrant

**Files:**
- Create: `scripts/ingest_workflows.py`
- Modify: `rag/service.py`
- Modify: `tests/test_service.py`

- [ ] **Step 1: Add a failing retrieval-text test**

```python
from rag.service import retrieval_text


def test_retrieval_text_uses_e5_passage_prefix():
    assert retrieval_text({
        "name": "Gmail to Sheets", "description": "Append rows.",
        "trigger": "gmail_trigger", "integrations": ["gmail", "google_sheets"],
    }).startswith("passage: Gmail to Sheets")
```

- [ ] **Step 2: Verify it fails before adding `retrieval_text`**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/test_service.py -q
```

Expected: FAIL with `ImportError` for `retrieval_text`.

- [ ] **Step 3: Implement ingestion**

`scripts/ingest_workflows.py` must:

```python
SOURCE = Path("vendor/n8n-workflows/workflows")
COLLECTION = "workflows"
MODEL_NAME = "intfloat/multilingual-e5-small"
```

It recursively reads `*.json`, skips invalid JSON after printing `skip <path>: <error>`, creates the collection with 384 cosine dimensions if absent, batches 64 vectors, and upserts Qdrant points. Use a deterministic UUID5 from `raw_ref` as each point ID. Print `indexed=<count> skipped=<count>` at completion.

- [ ] **Step 4: Verify unit tests pass**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/test_service.py -q
```

Expected: `2 passed`.

- [ ] **Step 5: Run real ingestion**

Run:

```powershell
.\backend\.venv\Scripts\python.exe scripts\ingest_workflows.py
```

Expected: `indexed=2075 skipped=0` or a clear count of malformed source files skipped.

- [ ] **Step 6: Commit**

```powershell
git add rag/service.py scripts/ingest_workflows.py tests/test_service.py
git commit -m "feat: ingest n8n workflows into Qdrant"
```

### Task 4: Search API

**Files:**
- Create: `rag/api.py`
- Create: `tests/test_api.py`
- Modify: `rag/service.py`

- [ ] **Step 1: Write a failing API contract test**

```python
from fastapi.testclient import TestClient
from rag.api import app


def test_search_returns_workflow_results(monkeypatch):
    monkeypatch.setattr("rag.api.search", lambda query, integrations, limit: [{
        "score": 0.9, "name": "Gmail to Sheets", "description": "Append rows.",
        "trigger": "gmail_trigger", "integrations": ["gmail", "google_sheets"],
        "raw_ref": "vendor/n8n-workflows/workflows/demo.json",
    }])

    response = TestClient(app).post("/rag/search", json={"query": "Gmail to Sheets"})

    assert response.status_code == 200
    assert response.json()["results"][0]["name"] == "Gmail to Sheets"
```

- [ ] **Step 2: Verify it fails because `rag.api` does not exist**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests/test_api.py -q
```

Expected: FAIL with `ModuleNotFoundError: No module named 'rag.api'`.

- [ ] **Step 3: Implement `search` and the route**

`rag/service.py` loads E5 once, encodes `query: <query>`, calls Qdrant `query_points`, applies an `integrations` MatchAny filter only when supplied, and returns payload plus score. `rag/api.py` defines:

```python
app = FastAPI()


@app.post("/rag/search")
def rag_search(request: SearchRequest) -> dict:
    return {"results": search(request.query, request.integrations, request.limit)}
```

`SearchRequest` requires non-empty `query`, accepts optional `integrations: list[str] = []`, and constrains `limit` to 1 through 10.

- [ ] **Step 4: Verify API and service tests pass**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests -q
```

Expected: `3 passed`.

- [ ] **Step 5: Start the API and verify by hand**

Run in terminal 1:

```powershell
.\backend\.venv\Scripts\python.exe -m uvicorn rag.api:app --port 8000
```

Run in terminal 2:

```powershell
Invoke-RestMethod -Method POST -Uri http://localhost:8000/rag/search -ContentType application/json -Body '{"query":"Lấy file đính kèm từ Gmail rồi ghi dữ liệu vào Google Sheets","integrations":["gmail","google_sheets"],"limit":3}'
```

Expected: JSON with up to three results. Each result has `score`, `name`, `description`, `trigger`, `integrations`, and `raw_ref`.

- [ ] **Step 6: Commit**

```powershell
git add rag/api.py rag/service.py tests/test_api.py
git commit -m "feat: add RAG search API"
```

### Task 5: Document the repeatable manual demo

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add a RAG demo section**

Document these exact commands: initialize the submodule, install dependencies, run `docker compose up -d`, run `scripts/ingest_workflows.py`, start Uvicorn, and send the PowerShell `Invoke-RestMethod` request from Task 4.

- [ ] **Step 2: Verify all checks from a clean terminal**

Run:

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests -q
docker compose ps
```

Expected: all tests pass and `qdrant` has status `running`.

- [ ] **Step 3: Commit**

```powershell
git add README.md
git commit -m "docs: explain local RAG demo"
```
