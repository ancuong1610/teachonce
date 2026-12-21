import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_local_n8n_catalog import ExportingRunner

from teachonce_ai.adapters.local_n8n_catalog import LocalN8nCatalog
from teachonce_ai.contracts.build_result import BuildDiagnostic
from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.contracts.workflow_draft import (
    WorkflowConfirmation,
    WorkflowDraft,
    workflow_draft_hash,
)
from teachonce_ai.ports import CapabilityCatalogSnapshot, PlanningPolicySnapshot
from teachonce_ai.runtime import RuntimeImportResult

PACKET_PATH = Path(__file__).parents[1] / "fixtures/backend/interaction-packet.json"

PROFILE = TargetRuntimeProfile.model_validate({
    "schemaVersion": "2.0.0",
    "profileId": "n8n-2-38-7-policy-v1",
    "profileVersion": "1.0.0",
    "runtime": "n8n",
    "runtimeVersion": "2.38.7",
    "knownNodeVersions": {
        "n8n-nodes-base.manualTrigger": [1],
        "n8n-nodes-base.noOp": [1],
    },
    "supportedCredentialTypes": [],
    "requiredWorkflowFields": [
        "name", "nodes", "active", "pinData", "settings", "nodeGroups", "connections"
    ],
    "prohibitedNodeTypes": [
        "n8n-nodes-base.code",
        "n8n-nodes-base.executeCommand",
        "n8n-nodes-base.httpRequest",
        "n8n-nodes-base.googleSheets",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.slack",
        "n8n-nodes-base.dataTable",
        "n8n-nodes-base.executeWorkflow",
        "n8n-nodes-base.webhook",
    ],
    "prohibitedOperations": [],
    "prohibitedPolicyVersion": "1.0.0",
    "metadataVersion": "local-profile",
})

CATALOG = CapabilityCatalogSnapshot.model_validate({
    "catalogVersion": "local-catalog-1",
    "capabilities": [
        {"capabilityId": "n8n.manualTrigger", "version": "1", "risk": "control"},
        {"capabilityId": "n8n.noOp", "version": "1", "risk": "transform"},
    ],
})

POLICY = PlanningPolicySnapshot.model_validate({
    "policyVersion": "local-policy-1",
    "rules": [{"policyId": "policy_credential_free", "instruction": "Use local safe nodes."}],
})

DRAFT_CONTENT = {
    "goal": "Represent the recorded YouTube visit.",
    "summary": "Start a manual workflow and complete without external effects.",
    "businessPhases": [{
        "businessPhaseId": "phase_local",
        "sequence": 1,
        "name": "Manual local workflow",
        "stepIds": ["step_trigger", "step_finish"],
        "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
    }],
    "steps": [
        {
            "stepId": "step_trigger",
            "sequence": 1,
            "name": "Start manually",
            "description": "Start the workflow manually.",
            "kind": "trigger",
            "capability": "n8n.manualTrigger",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
        },
        {
            "stepId": "step_finish",
            "sequence": 2,
            "name": "Complete safely",
            "description": "Complete without external effects.",
            "kind": "transform",
            "capability": "n8n.noOp",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_trigger"}],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "confirmable", "issues": []},
    "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
}

BUILD_CANDIDATE = {
    "schemaVersion": "2.0.0",
    "workflow": {
        "name": "Local inactive draft",
        "nodes": [
            {
                "id": "manual_1",
                "name": "Manual Trigger",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "noop_1",
                "name": "No Operation",
                "type": "n8n-nodes-base.noOp",
                "typeVersion": 1,
                "position": [200, 0],
                "parameters": {},
            },
        ],
        "active": False,
        "pinData": {},
        "settings": {"executionOrder": "v1"},
        "nodeGroups": [],
        "connections": {
            "Manual Trigger": {
                "main": [[{"node": "No Operation", "type": "main", "index": 0}]]
            }
        },
    },
    "connectionSlots": [],
    "report": {
        "totalIrSteps": 2,
        "implementedSteps": 2,
        "incompleteSteps": 0,
        "unsupportedSteps": 0,
        "steps": [
            {"irStepId": "step_trigger", "status": "implemented", "nodeIds": ["manual_1"]},
            {"irStepId": "step_finish", "status": "implemented", "nodeIds": ["noop_1"]},
        ],
    },
    "diagnostics": [],
}


class FixtureModel:
    model_id = "fixture-model"

    def __init__(self, build_response=BUILD_CANDIDATE):
        self.calls = []
        self.build_response = build_response

    def generate(self, request, *, max_output_tokens):
        self.calls.append(request)
        return DRAFT_CONTENT if "packet" in request else self.build_response


class FixtureRetrieval:
    def __init__(self):
        self.calls = []

    def search(self, query, *, corpus_version, limit):
        self.calls.append((query, corpus_version, limit))
        return []


class FixtureRuntime:
    def __init__(self, result=None):
        self.calls = []
        self.result = result or RuntimeImportResult(imported=True, diagnostics=[])

    def import_inactive(self, workflow, profile):
        self.calls.append(workflow)
        return self.result


def dependencies(*, model=None, runtime=None):
    from teachonce_ai.local_pipeline import LocalPipelineDependencies

    return LocalPipelineDependencies(
        model=model or FixtureModel(),
        retrieval=FixtureRetrieval(),
        catalog=CATALOG,
        policy=POLICY,
        profile=PROFILE,
        runtime=runtime or FixtureRuntime(),
        corpus_version="local-1",
        mcp=LocalN8nCatalog(ExportingRunner([
            {"name": "n8n-nodes-base.manualTrigger", "version": 1,
             "displayName": "Manual Trigger", "group": ["trigger"], "properties": []},
            {"name": "n8n-nodes-base.noOp", "version": 1,
             "displayName": "No Operation", "group": ["transform"], "properties": []},
        ])),
    )


def test_manual_mode_stops_after_draft(tmp_path):
    from teachonce_ai.local_pipeline import run_local_pipeline

    fixtures = dependencies()
    result = run_local_pipeline(
        PACKET_PATH, mode="manual", output_dir=tmp_path, dependencies=fixtures
    )

    assert result.stage == "draft"
    assert result.draft_path.exists()
    assert json.loads(result.draft_path.read_text())["draftId"] == "draft_local"
    assert len(fixtures.model.calls) == 1
    assert result.finalization is None
    assert result.build is None
    assert fixtures.runtime.calls == []


def test_review_only_dependencies_load_gmail_and_sheets_capabilities():
    from teachonce_ai.local_pipeline import load_local_dependencies

    dependencies = load_local_dependencies(model_fixture=True, review_only=True)

    assert {
        capability.capability_id for capability in dependencies.catalog.capabilities
    } >= {"gmail.email_received", "gmail.get_attachment", "google_sheets.append_rows"}


def test_local_policy_instructs_the_two_supported_node_mappings():
    from teachonce_ai.local_pipeline import load_local_dependencies

    instruction = load_local_dependencies(model_fixture=True).policy.rules[0].instruction

    assert "n8n.manualTrigger as a trigger" in instruction
    assert "n8n.noOp as a transform" in instruction


def test_auto_confirm_builds_and_imports_only_when_requested(tmp_path):
    from teachonce_ai.local_pipeline import run_local_pipeline

    fixtures = dependencies()
    result = run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        output_dir=tmp_path,
        dependencies=fixtures,
    )

    assert result.stage == "built"
    assert result.finalization.ir.status == "confirmed"
    assert result.build.status == "IMPORTABLE_DRAFT"
    assert len(fixtures.model.calls) == 2
    assert fixtures.runtime.calls == []

    import_fixtures = dependencies()
    imported = run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        import_inactive=True,
        output_dir=tmp_path,
        dependencies=import_fixtures,
    )

    assert imported.stage == "imported"
    assert len(imported.runtime_import.diagnostics) == 0
    assert import_fixtures.runtime.calls == [imported.build.workflow]


def test_auto_confirm_saves_blocked_draft_without_building_or_importing(tmp_path):
    blocked = json.loads(json.dumps(DRAFT_CONTENT))
    blocked["readiness"] = {
        "status": "confirmable",
        "issues": [{
            "issueId": "issue_filter", "severity": "blocking", "message": "Filter unresolved",
        }],
    }
    model = FixtureModel()

    def generate(request, *, max_output_tokens):
        return blocked if "packet" in request else BUILD_CANDIDATE

    model.generate = generate
    runtime = FixtureRuntime()
    from teachonce_ai.local_pipeline import run_local_pipeline

    result = run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        import_inactive=True,
        output_dir=tmp_path,
        dependencies=dependencies(model=model, runtime=runtime),
    )

    assert result.stage == "draft"
    assert result.draft_path.exists()
    assert runtime.calls == []


def test_auto_confirm_uses_local_actor_and_utc_confirmation(tmp_path, monkeypatch):
    import teachonce_ai.local_pipeline as pipeline

    captured = {}
    finalize = pipeline.finalize_workflow

    def capture_confirmation(draft, confirmation):
        captured["confirmation"] = confirmation
        return finalize(draft, confirmation)

    monkeypatch.setattr(pipeline, "finalize_workflow", capture_confirmation)

    result = pipeline.run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        output_dir=tmp_path,
        dependencies=dependencies(),
    )

    confirmation = captured["confirmation"]
    assert result.finalization.ir.status == "confirmed"
    assert confirmation.actor_id == "local-auto-confirm"
    assert confirmation.confirmed_at.tzinfo is not None
    assert confirmation.draft_content_hash == result.finalization.ir.source.draft_content_hash
    assert confirmation.draft_revision == result.finalization.ir.source.draft_revision
    assert confirmation.catalog_version == result.finalization.ir.source.catalog_version
    assert confirmation.policy_version == result.finalization.ir.source.policy_version


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda payload: payload["privacy"].update(credentialsIncluded=True),
            "credentials",
        ),
        (
            lambda payload: payload["privacy"].update(allowedForAI=False),
            "not allowed for AI",
        ),
        (lambda payload: payload["phases"][0].update(sequence=2), "phase sequences"),
    ],
)
def test_invalid_packet_stops_before_planning(tmp_path, mutate, message):
    payload = json.loads(PACKET_PATH.read_text())
    mutate(payload)
    packet_path = tmp_path / "packet.json"
    packet_path.write_text(json.dumps(payload))
    fixtures = dependencies()

    from teachonce_ai.local_pipeline import run_local_pipeline

    with pytest.raises(ValueError, match=message):
        run_local_pipeline(
            packet_path, mode="auto-confirm", output_dir=tmp_path, dependencies=fixtures
        )

    assert fixtures.model.calls == []
    assert fixtures.retrieval.calls == []
    assert fixtures.runtime.calls == []


def test_confirmation_hash_drift_stops_before_building(tmp_path, monkeypatch):
    from teachonce_ai import local_pipeline

    fixtures = dependencies()
    local_pipeline.run_local_pipeline(
        PACKET_PATH, mode="manual", output_dir=tmp_path, dependencies=fixtures
    )
    fixtures.model.calls.clear()
    fixtures.retrieval.calls.clear()
    draft = WorkflowDraft.model_validate_json((tmp_path / "workflow-draft.json").read_text())
    confirmation = WorkflowConfirmation(
        schemaVersion="2.0.0",
        confirmationId="confirm_drifted",
        draftId=draft.draft_id,
        draftRevision=draft.revision,
        draftContentHash="0" * 64,
        actorId="local-reviewer",
        confirmedAt="2026-09-12T00:00:00Z",
        catalogVersion=draft.catalog_version,
        policyVersion=draft.policy_version,
    )
    confirmation_path = tmp_path / "confirmation.json"
    confirmation_path.write_text(confirmation.model_dump_json(by_alias=True))
    monkeypatch.setattr(local_pipeline, "load_local_dependencies", lambda **_: fixtures)

    assert local_pipeline.main([
        "--packet", str(PACKET_PATH),
        "--manual-review",
        "--confirmation", str(confirmation_path),
        "--model-fixture",
        "--output-dir", str(tmp_path),
    ]) == 1

    assert fixtures.model.calls == []
    assert fixtures.retrieval.calls == []
    assert fixtures.runtime.calls == []


def test_invalid_build_presentation_uses_deterministic_compilation(tmp_path):
    model = FixtureModel(build_response={"workflow": "invalid"})
    runtime = FixtureRuntime()

    from teachonce_ai.local_pipeline import run_local_pipeline

    result = run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        import_inactive=True,
        output_dir=tmp_path,
        dependencies=dependencies(model=model, runtime=runtime),
    )

    assert result.stage == "imported"
    assert result.build.status == "IMPORTABLE_DRAFT"
    assert len(runtime.calls) == 1


def test_runtime_import_failure_stops_after_one_inactive_import_attempt(tmp_path):
    runtime = FixtureRuntime(RuntimeImportResult(
        imported=False,
        diagnostics=[BuildDiagnostic(
            severity="error", code="RUNTIME_IMPORT_FAILED", message="import rejected"
        )],
    ))

    from teachonce_ai.local_pipeline import run_local_pipeline

    result = run_local_pipeline(
        PACKET_PATH,
        mode="auto-confirm",
        import_inactive=True,
        output_dir=tmp_path,
        dependencies=dependencies(runtime=runtime),
    )

    assert result.stage == "runtime_failed"
    assert result.runtime_import.imported is False
    assert len(runtime.calls) == 1


def test_cli_manual_review_uses_fixture_dependencies_and_writes_result(tmp_path):
    result = subprocess.run([
        sys.executable,
        "-m", "teachonce_ai.local_pipeline",
        "--packet", str(PACKET_PATH),
        "--manual-review",
        "--model-fixture",
        "--output-dir", str(tmp_path),
    ], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "workflow-draft.json").exists()
    assert json.loads((tmp_path / "result.json").read_text()) == {
        "diagnostics": [],
        "draftPath": str(tmp_path / "workflow-draft.json"),
        "stage": "draft",
    }


def test_cli_manual_confirmation_finalizes_persisted_draft(tmp_path, monkeypatch):
    from teachonce_ai.local_pipeline import main
    monkeypatch.setattr("teachonce_ai.local_pipeline.load_local_dependencies",
                        lambda **_: dependencies())

    assert main([
        "--packet", str(PACKET_PATH),
        "--manual-review",
        "--model-fixture",
        "--output-dir", str(tmp_path),
    ]) == 0
    draft = WorkflowDraft.model_validate_json((tmp_path / "workflow-draft.json").read_text())
    confirmation = WorkflowConfirmation(
        schemaVersion="2.0.0",
        confirmationId="confirm_manual",
        draftId=draft.draft_id,
        draftRevision=draft.revision,
        draftContentHash=workflow_draft_hash(draft),
        actorId="local-reviewer",
        confirmedAt="2026-09-12T00:00:00Z",
        catalogVersion=draft.catalog_version,
        policyVersion=draft.policy_version,
    )
    confirmation_path = tmp_path / "confirmation.json"
    confirmation_path.write_text(confirmation.model_dump_json(by_alias=True))

    exit_code = main([
        "--packet", str(PACKET_PATH),
        "--manual-review",
        "--confirmation", str(confirmation_path),
        "--model-fixture",
        "--output-dir", str(tmp_path),
    ])

    assert exit_code == 0
    assert json.loads((tmp_path / "result.json").read_text())["stage"] == "built"


def test_cli_reports_missing_model_name_without_exposing_configuration(monkeypatch, capsys):
    from teachonce_ai.local_pipeline import main

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("TEACHONCE_PLAN_MODEL", raising=False)

    assert main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--output-dir", "ignored"
    ]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "stage": "failed",
        "draftPath": None,
        "diagnostics": [{
            "severity": "error",
            "code": "PIPELINE_INPUT_FAILED",
            "message": "Local pipeline input or configuration is invalid",
        }],
    }


def test_cli_reports_sanitized_openrouter_failure(monkeypatch, capsys):
    from teachonce_ai import local_pipeline
    from teachonce_ai.adapters.openrouter import OpenRouterAdapterError

    def fail_to_load_dependencies(**_):
        raise OpenRouterAdapterError("OpenRouter request failed (HTTP 401)")

    monkeypatch.setattr(local_pipeline, "load_local_dependencies", fail_to_load_dependencies)

    assert local_pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--output-dir", "ignored"
    ]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "stage": "failed",
        "draftPath": None,
        "diagnostics": [{
            "severity": "error",
            "code": "LOCAL_MCP_FAILED",
            "message": "Local MCP discovery or validation failed",
        }],
    }


def test_cli_reports_plan_model_failure(monkeypatch, capsys):
    from teachonce_ai import local_pipeline
    from teachonce_ai.plan import PlanModelError

    monkeypatch.setattr(
        local_pipeline,
        "load_local_dependencies",
        lambda **_: object(),
    )
    monkeypatch.setattr(
        local_pipeline,
        "run_local_pipeline",
        lambda *args, **kwargs: (_ for _ in ()).throw(PlanModelError("model generation failed")),
    )

    assert local_pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--output-dir", "ignored"
    ]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "stage": "failed",
        "draftPath": None,
        "diagnostics": [{
            "severity": "error",
            "code": "PLAN_MODEL_FAILED",
            "message": "Plan model generation or validation failed",
            "planDiagnostics": [],
        }],
    }


@pytest.mark.parametrize("arguments", [
    ["--packet", str(PACKET_PATH)],
    ["--packet", str(PACKET_PATH), "--manual-review", "--auto-confirm"],
    ["--packet", str(PACKET_PATH), "--auto-confirm", "--confirmation", "confirmation.json"],
    ["--packet", str(PACKET_PATH), "--manual-review", "--import-inactive"],
])
def test_cli_rejects_invalid_mode_combinations(arguments):
    from teachonce_ai.local_pipeline import main

    with pytest.raises(SystemExit) as error:
        main(arguments)

    assert error.value.code == 2


def test_cli_allows_review_only_manual_draft_without_import(tmp_path, monkeypatch):
    import teachonce_ai.local_pipeline as pipeline

    monkeypatch.setattr(pipeline, "load_local_dependencies", lambda **_: dependencies())

    exit_code = pipeline.main([
        "--packet", str(PACKET_PATH),
        "--manual-review",
        "--review-only",
        "--output-dir", str(tmp_path),
    ])

    assert exit_code == 0
    assert json.loads((tmp_path / "result.json").read_text())["stage"] == "draft"


@pytest.mark.parametrize(
    ("error", "code"), [
        (ValueError("bad input"), "PIPELINE_INPUT_FAILED"),
        (RuntimeError("private MCP detail"), "LOCAL_MCP_FAILED"),
    ],
)
def test_cli_returns_safe_phase_diagnostic_for_uncaught_errors(tmp_path, monkeypatch, error, code):
    import teachonce_ai.local_pipeline as pipeline

    def fail_dependencies(**_):
        raise error

    monkeypatch.setattr(pipeline, "load_local_dependencies", fail_dependencies)
    assert pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--model-fixture",
        "--output-dir", str(tmp_path),
    ]) == 1
    assert json.loads((tmp_path / "result.json").read_text())["diagnostics"][0]["code"] == code


def test_cli_returns_plan_failure_code_without_model_detail(tmp_path, monkeypatch):
    import teachonce_ai.local_pipeline as pipeline
    from teachonce_ai.plan import PlanModelError

    monkeypatch.setattr(pipeline, "load_local_dependencies", lambda **_: dependencies())
    def fail_plan(*args, **kwargs):
        raise PlanModelError(json.dumps([
            {"location": ["steps", 0], "type": "model_output_error",
             "message": "model used an untrusted capability/version pair"}
        ]))

    monkeypatch.setattr(pipeline, "run_local_pipeline", fail_plan)
    assert pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--model-fixture",
        "--output-dir", str(tmp_path),
    ]) == 1
    diagnostic = json.loads((tmp_path / "result.json").read_text())["diagnostics"][0]
    assert diagnostic["code"] == "PLAN_MODEL_FAILED"
    assert diagnostic["planDiagnostics"] == [{
        "location": ["<field>", 0], "type": "model_output_error",
        "message": "model used an untrusted capability/version pair",
    }]


def test_cli_does_not_expose_non_json_plan_error_message(tmp_path, monkeypatch):
    import teachonce_ai.local_pipeline as pipeline
    from teachonce_ai.plan import PlanModelError

    monkeypatch.setattr(pipeline, "load_local_dependencies", lambda **_: dependencies())
    monkeypatch.setattr(
        pipeline,
        "run_local_pipeline",
        lambda *args, **kwargs: (_ for _ in ()).throw(PlanModelError("private model response")),
    )
    pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--model-fixture",
        "--output-dir", str(tmp_path),
    ])
    diagnostic = json.loads((tmp_path / "result.json").read_text())["diagnostics"][0]
    assert diagnostic["planDiagnostics"] == []
    assert "private" not in str(diagnostic)


def test_cli_exposes_known_semantic_validation_rule_without_input(tmp_path, monkeypatch):
    import teachonce_ai.local_pipeline as pipeline
    from teachonce_ai.plan import PlanModelError

    monkeypatch.setattr(pipeline, "load_local_dependencies", lambda **_: dependencies())
    error = PlanModelError(json.dumps([{
        "location": ["steps", 0, "provenance", 0], "type": "value_error",
        "message": "observed provenance has invalid reference family",
    }]))
    monkeypatch.setattr(
        pipeline, "run_local_pipeline", lambda *args, **kwargs: (_ for _ in ()).throw(error)
    )
    pipeline.main([
        "--packet", str(PACKET_PATH), "--auto-confirm", "--model-fixture",
        "--output-dir", str(tmp_path),
    ])
    diagnostic = json.loads((tmp_path / "result.json").read_text())["diagnostics"][0]
    assert diagnostic["planDiagnostics"][0]["message"] == (
        "observed provenance has invalid reference family"
    )
