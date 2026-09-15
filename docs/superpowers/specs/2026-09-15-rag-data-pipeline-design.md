# RAG Data Pipeline Design

## Goal

Provide a local demo that indexes n8n workflow JSON files into Qdrant and returns relevant workflow examples for a Vietnamese natural-language query.

## Scope

- Qdrant runs locally in Docker on port 6333.
- Source workflow JSON files live under the `vendor/n8n-workflows` submodule and remain unchanged.
- `scripts/ingest_workflows.py` reads `vendor/n8n-workflows/workflows/**/*.json`, derives minimal metadata, creates multilingual embeddings locally with `intfloat/multilingual-e5-small`, and upserts them to the `workflows` Qdrant collection.
- A small FastAPI service exposes `POST /rag/search` on port 8000. It embeds a query locally, searches Qdrant, optionally filters by integrations, and returns the top results.
- The result includes `score`, `name`, `description`, `trigger`, `integrations`, and `raw_ref`.

## Out of scope

- Workflow generation, n8n execution, Agent tool registration, authentication, an HTTP indexing endpoint, and a UI.

## Data model

The raw JSON is the source of truth. The ingest script derives this payload for Qdrant:

```json
{
  "name": "Gmail attachment to Google Sheets",
  "description": "Read a Gmail attachment and append parsed rows to Google Sheets.",
  "trigger": "Gmail",
  "integrations": ["gmail", "google_sheets"],
  "source_file": "gmail-to-sheets.json",
  "raw_ref": "raw/gmail-to-sheets.json"
}
```

The embedding input is the same fields flattened into one string, prefixed with `passage: `. Search queries use the `query: ` prefix required by E5.

## Data flow

```text
vendor/n8n-workflows/workflows/**/*.json -> ingest script -> E5 local embedding -> Qdrant workflows collection
search request -> E5 local embedding -> Qdrant search -> JSON results
```

If a source file cannot be parsed, ingest reports its filename and continues with the next file. If Qdrant is unavailable, both commands fail with a clear connection error. An empty query returns HTTP 422.

## Verification

A small test uses an in-memory fake Qdrant client and a fake embedder. It proves that ingest builds the expected payload and that `/rag/search` returns the matching workflow first. Manual verification uses the actual local Qdrant container, a sample workflow in `raw/`, the ingest command, and a PowerShell request to the search endpoint.
