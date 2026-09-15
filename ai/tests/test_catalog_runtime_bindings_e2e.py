from test_gmail_to_sheets_e2e import run_fixture_pipeline


def test_catalog_only_fixture_builds_without_service_specific_code():
    result = run_fixture_pipeline(
        "catalog-only-interaction-packet.json", "catalog-only-review-catalog.json"
    )

    assert result.build.importable
    assert {node["type"] for node in result.build.workflow.nodes} == {
        "n8n-nodes-base.manualTrigger", "n8n-nodes-base.noOp"
    }
