from rag.service import retrieval_text, workflow_payload


def test_workflow_payload_extracts_retrieval_metadata():
    workflow = {
        "name": "Gmail to Sheets",
        "description": "Append attachment rows to a spreadsheet.",
        "nodes": [
            {"type": "n8n-nodes-base.gmailTrigger"},
            {"type": "n8n-nodes-base.googleSheets"},
        ],
    }

    assert workflow_payload(workflow, "vendor/n8n-workflows/workflows/demo.json") == {
        "name": "Gmail to Sheets",
        "description": "Append attachment rows to a spreadsheet.",
        "trigger": "gmail_trigger",
        "integrations": ["gmail", "google_sheets"],
        "node_count": 2,
        "raw_ref": "vendor/n8n-workflows/workflows/demo.json",
    }


def test_workflow_payload_ignores_nodes_without_a_type():
    result = workflow_payload({"nodes": [{}]}, "x")

    assert result["integrations"] == []
    assert result["trigger"] == ""


def test_workflow_payload_normalizes_acronym_node_types():
    result = workflow_payload({"nodes": [{"type": "n8n-nodes-base.readPDF"}]}, "x")

    assert result["integrations"] == ["read_pdf"]


def test_retrieval_text_uses_e5_passage_format():
    payload = {
        "name": "Gmail to Sheets",
        "description": "Append attachment rows.",
        "trigger": "gmail_trigger",
        "integrations": ["gmail", "google_sheets"],
    }

    assert retrieval_text(payload) == (
        "passage: Gmail to Sheets Append attachment rows. gmail_trigger gmail google_sheets"
    )
