import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema.validators import Draft202012Validator
from pydantic import BaseModel

from teachonce_ai.contracts import schema_export
from teachonce_ai.contracts.build_result import BuildCandidate, N8nWorkflowCandidate
from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.contracts.schema_export import export_schemas
from teachonce_ai.minimal_checker import check_workflow

SCHEMA_FILENAMES = {
    "interaction-packet.schema.json",
    "process-draft.schema.json",
    "clarification.schema.json",
    "workflow-ir.schema.json",
    "n8n-artifact.schema.json",
    "build-candidate.schema.json",
    "build-result.schema.json",
}

V1_SCHEMA_FILENAMES = SCHEMA_FILENAMES - {
    "build-candidate.schema.json",
    "build-result.schema.json",
}


class DummyV1(BaseModel):
    pass


class DummyV2(BaseModel):
    pass


def test_v1_and_v2_versions_coexist_without_relaxing_v1():
    from pydantic import TypeAdapter, ValidationError

    from teachonce_ai.contracts.common import SchemaVersion, SchemaVersionV2

    assert TypeAdapter(SchemaVersion).validate_python("1.0.0") == "1.0.0"
    assert TypeAdapter(SchemaVersionV2).validate_python("2.0.0") == "2.0.0"
    with pytest.raises(ValidationError):
        TypeAdapter(SchemaVersion).validate_python("2.0.0")
    with pytest.raises(ValidationError):
        TypeAdapter(SchemaVersionV2).validate_python("1.0.0")


def test_schema_id_uses_each_definition_version(tmp_path: Path, monkeypatch):
    definitions = (
        schema_export.SchemaDefinition("dummy-v1.schema.json", "1.0.0", DummyV1),
        schema_export.SchemaDefinition("dummy-v2.schema.json", "2.0.0", DummyV2),
    )
    monkeypatch.setattr(schema_export, "SCHEMAS", definitions)

    for definition, path in zip(definitions, export_schemas(tmp_path), strict=True):
        schema = json.loads(path.read_text())
        assert schema["$id"] == (
            f"https://teachonce.dev/schemas/{definition.contract_version}/{path.name}"
        )


def test_v2_build_roots_are_exported_with_v2_ids(tmp_path: Path):
    schemas = {path.name: json.loads(path.read_text()) for path in export_schemas(tmp_path)}

    assert schemas["build-candidate.schema.json"]["$id"] == (
        "https://teachonce.dev/schemas/2.0.0/build-candidate.schema.json"
    )
    assert schemas["build-result.schema.json"]["$id"] == (
        "https://teachonce.dev/schemas/2.0.0/build-result.schema.json"
    )


def test_v1_schemas_remain_byte_identical_when_v2_roots_are_exported(tmp_path: Path):
    repository_schemas = Path(__file__).parents[2] / "schemas"
    v1_definitions = tuple(
        definition
        for definition in schema_export.SCHEMAS
        if definition.filename in V1_SCHEMA_FILENAMES
    )
    original_definitions = schema_export.SCHEMAS
    try:
        schema_export.SCHEMAS = v1_definitions
        export_schemas(tmp_path)
    finally:
        schema_export.SCHEMAS = original_definitions

    for filename in V1_SCHEMA_FILENAMES:
        assert (tmp_path / filename).read_bytes() == (repository_schemas / filename).read_bytes()


def test_committed_schemas_match_models(tmp_path: Path):
    generated = export_schemas(tmp_path)
    repository_schemas = Path(__file__).parents[2] / "schemas"
    generated_filenames = {path.name for path in generated}
    assert generated_filenames == SCHEMA_FILENAMES
    assert {path.name for path in repository_schemas.glob("*.json")} == generated_filenames
    for generated_path in generated:
        assert generated_path.read_text() == (
            repository_schemas / generated_path.name
        ).read_text()


def test_exported_schemas_are_versioned_draft_2020_12(tmp_path: Path):
    versions = {
        definition.filename: definition.contract_version
        for definition in schema_export.SCHEMAS
    }
    for path in export_schemas(tmp_path):
        schema = json.loads(path.read_text())
        Draft202012Validator.check_schema(schema)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"] == f"https://teachonce.dev/schemas/{versions[path.name]}/{path.name}"


def test_exported_properties_use_camel_case_aliases(tmp_path: Path):
    for path in export_schemas(tmp_path):
        schema = json.loads(path.read_text())
        object_schemas = [schema, *schema.get("$defs", {}).values()]
        property_names = {
            name for object_schema in object_schemas for name in object_schema.get("properties", {})
        }
        assert property_names
        assert all("_" not in name for name in property_names)


def test_export_is_sorted_and_byte_identical_on_second_generation(tmp_path: Path):
    first_paths = export_schemas(tmp_path)
    first_contents = {path.name: path.read_bytes() for path in first_paths}

    second_paths = export_schemas(tmp_path)

    assert {path.name: path.read_bytes() for path in second_paths} == first_contents
    for path in second_paths:
        schema = json.loads(path.read_text())
        assert path.read_text() == json.dumps(schema, indent=2, sort_keys=True) + "\n"


def test_backend_fixture_validates_with_exported_json_schema():
    ai_root = Path(__file__).parents[2]
    schema = json.loads((ai_root / "schemas" / "interaction-packet.schema.json").read_text())
    fixture = json.loads(
        (ai_root / "fixtures" / "gmail-to-sheets" / "interaction-packet.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(fixture)


def test_manual_trigger_noop_fixture_is_a_checked_v2_candidate():
    fixture_path = (
        Path(__file__).parents[2] / "fixtures" / "local-runtime" / "manual-trigger-noop.json"
    )
    fixture = json.loads(fixture_path.read_text())
    candidate = N8nWorkflowCandidate.model_validate(fixture)
    profile = TargetRuntimeProfile.model_validate({
        "schemaVersion": "2.0.0",
        "profileId": "n8n-local",
        "profileVersion": "1.0.0",
        "runtime": "n8n",
        "runtimeVersion": "2.38.7",
        "knownNodeVersions": {
            "n8n-nodes-base.manualTrigger": [1],
            "n8n-nodes-base.noOp": [1],
        },
        "supportedCredentialTypes": [],
        "requiredWorkflowFields": [
            "name", "nodes", "active", "pinData", "settings", "nodeGroups", "connections",
        ],
        "prohibitedNodeTypes": [
            "n8n-nodes-base.code", "n8n-nodes-base.executeCommand",
            "n8n-nodes-base.httpRequest", "n8n-nodes-base.googleSheets",
            "n8n-nodes-base.gmail", "n8n-nodes-base.slack",
            "n8n-nodes-base.dataTable", "n8n-nodes-base.executeWorkflow",
            "n8n-nodes-base.webhook",
        ],
        "prohibitedOperations": [],
        "prohibitedPolicyVersion": "1.0.0",
        "metadataVersion": "1.0.0",
    })

    assert BuildCandidate.model_validate({
        "schemaVersion": "2.0.0",
        "workflow": fixture,
        "connectionSlots": [],
        "report": {
            "totalIrSteps": 0,
            "implementedSteps": 0,
            "incompleteSteps": 0,
            "unsupportedSteps": 0,
            "steps": [],
        },
        "diagnostics": [],
    }).workflow == candidate
    assert check_workflow(fixture, profile) == []


def load_fixture(name: str) -> dict:
    return json.loads(
        (Path(__file__).parents[2] / "fixtures" / "gmail-to-sheets" / name).read_text()
    )


@pytest.mark.parametrize("location", ["trigger", "step", "artifact"])
def test_exported_schemas_reject_malformed_connection_refs(tmp_path: Path, location):
    schemas = {path.name: json.loads(path.read_text()) for path in export_schemas(tmp_path)}
    if location == "artifact":
        payload = load_fixture("expected-n8n-artifact.json")
        payload["connectionSlots"][0]["connectionRef"] = "conn_bad.ref"
        schema = schemas["n8n-artifact.schema.json"]
    else:
        payload = load_fixture("expected-workflow-ir.json")
        target = payload["trigger"] if location == "trigger" else payload["steps"][-1]
        target["connectionRef"] = "conn_bad.ref"
        schema = schemas["workflow-ir.schema.json"]
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(payload)


def test_exported_schema_rejects_unconfirmed_workflow_status(tmp_path: Path):
    schemas = {path.name: json.loads(path.read_text()) for path in export_schemas(tmp_path)}
    payload = deepcopy(load_fixture("expected-workflow-ir.json"))
    payload["status"] = "draft"
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schemas["workflow-ir.schema.json"]).validate(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [("runtime", "zapier"), ("compatibilityProfile", "future-profile")],
)
def test_exported_schema_rejects_unknown_artifact_target(tmp_path: Path, field, value):
    schemas = {path.name: json.loads(path.read_text()) for path in export_schemas(tmp_path)}
    payload = deepcopy(load_fixture("expected-n8n-artifact.json"))
    payload["target"][field] = value
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schemas["n8n-artifact.schema.json"]).validate(payload)
