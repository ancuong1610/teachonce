from fastapi.testclient import TestClient

from rag.api import app


def test_search_returns_workflow_results(monkeypatch):
    monkeypatch.setattr("rag.api.search", lambda query, integrations, limit: [{
        "score": 0.9,
        "name": "Gmail to Sheets",
        "description": "Append rows.",
        "trigger": "gmail_trigger",
        "integrations": ["gmail", "google_sheets"],
        "raw_ref": "vendor/n8n-workflows/workflows/demo.json",
    }])

    response = TestClient(app).post("/rag/search", json={"query": "Gmail to Sheets"})

    assert response.status_code == 200
    assert response.json()["results"][0]["name"] == "Gmail to Sheets"
