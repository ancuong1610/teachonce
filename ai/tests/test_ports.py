import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from teachonce_ai.ports import CapabilityCatalogSnapshot, CapabilityRuntimeBinding


def test_runtime_binding_rejects_parameter_binding_without_exactly_one_source():
    with pytest.raises(ValidationError, match="exactly one source"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [{"parameterPath": "resource", "sourceKind": "constant"}],
        })


def test_runtime_binding_rejects_duplicate_parameter_paths():
    with pytest.raises(ValidationError, match="duplicate parameterPath"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [
                {"parameterPath": "resource", "sourceKind": "constant", "constant": "sheet"},
                {"parameterPath": "resource", "sourceKind": "constant", "constant": "sheet"},
            ],
        })


def test_runtime_binding_rejects_secret_shaped_constants():
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [{
                "parameterPath": "resource",
                "sourceKind": "constant",
                "constant": {"accessToken": "not-allowed"},
            }],
        })


@pytest.mark.parametrize("field", ["constant", "sourceField"])
def test_runtime_binding_rejects_expressions(field):
    binding = {
        "parameterPath": "sheetName.value",
        "sourceKind": "constant" if field == "constant" else "config",
        field: "={{ $json.sheet }}",
    }

    with pytest.raises(ValidationError, match="expressions are not allowed"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [binding],
        })


@pytest.mark.parametrize("field", ["constant", "sourceField"])
def test_runtime_binding_rejects_direct_resource_ids(field):
    binding = {
        "parameterPath": "documentId.value",
        "sourceKind": "constant" if field == "constant" else "connection_slot",
        field: "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
    }

    with pytest.raises(ValidationError, match="runtime resource IDs are not allowed"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [binding],
        })


def test_runtime_binding_allows_opaque_connection_references():
    binding = CapabilityRuntimeBinding.model_validate({
        "runtime": "n8n",
        "nodeType": "n8n-nodes-base.googleSheets",
        "allowedVersions": [4.7],
        "parameterBindings": [{
            "parameterPath": "documentId.value",
            "sourceKind": "connection_slot",
            "sourceField": "conn_sheet_target",
            "unresolvedAllowed": True,
        }],
    })

    assert binding.parameter_bindings[0].source_field == "conn_sheet_target"


def test_runtime_binding_rejects_duplicate_runtime_input_names():
    with pytest.raises(ValidationError, match="duplicate runtime input name"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "runtimeInputs": [{"name": "rows"}, {"name": "rows"}],
        })


def test_runtime_binding_rejects_duplicate_runtime_output_names():
    with pytest.raises(ValidationError, match="duplicate runtime output name"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "runtimeOutputs": [{"name": "rows"}, {"name": "rows"}],
        })


def test_gmail_to_sheets_catalog_declares_runtime_bindings():
    fixture = Path(__file__).parents[1] / "fixtures/backend/gmail-to-sheets-review-catalog.json"

    catalog = CapabilityCatalogSnapshot.model_validate(json.loads(fixture.read_text()))
    append_binding = next(
        binding
        for capability in catalog.capabilities
        if capability.capability_id == "google_sheets.append_rows"
        for binding in capability.runtime_bindings
    )

    assert [
        (
            binding.parameter_path,
            binding.source_kind,
            binding.constant,
            binding.source_field,
            binding.unresolved_allowed,
        )
        for binding in append_binding.parameter_bindings
    ] == [
            ("resource", "constant", "sheet", None, False),
            ("operation", "constant", "append", None, False),
            ("sheetName.value", "config", None, "tabName", False),
            ("columns.mappingMode", "constant", "defineBelow", None, False),
            ("columns.value", "config", None, "columnMapping", False),
            ("documentId.value", "connection_slot", None, "resourceRef", True),
    ]
    assert append_binding.runtime_inputs[0].name == "rows"

    gmail_binding = next(
        binding
        for capability in catalog.capabilities
        if capability.capability_id == "gmail.email_received"
        for binding in capability.runtime_bindings
    )
    assert [output.name for output in gmail_binding.runtime_outputs] == ["message", "attachment"]
    assert append_binding.runtime_outputs == []

    read_binding = next(
        binding
        for capability in catalog.capabilities
        if capability.capability_id == "google_sheets.read_rows"
        for binding in capability.runtime_bindings
    )
    assert [output.name for output in read_binding.runtime_outputs] == ["rows"]


def test_runtime_binding_accepts_field_reference_and_output_fields():
    binding = CapabilityRuntimeBinding.model_validate({
        "runtime": "n8n",
        "nodeType": "n8n-nodes-base.gmail",
        "allowedVersions": [2.2],
        "parameterBindings": [{
            "parameterPath": "messageId",
            "sourceKind": "field_reference",
            "sourceField": "id",
        }],
        "outputFields": ["id", "From", "Subject", "internalDate"],
    })

    assert binding.parameter_bindings[0].source_kind == "field_reference"
    assert binding.parameter_bindings[0].source_field == "id"
    assert binding.output_fields == ["id", "From", "Subject", "internalDate"]


@pytest.mark.parametrize("constant", ["={{ $json.id }}", "={{ $json.id + 1 }}", "=foo"])
def test_runtime_binding_rejects_all_expressions_in_constants(constant):
    with pytest.raises(ValidationError, match="expressions are not allowed"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.gmail",
            "allowedVersions": [2.2],
            "parameterBindings": [{
                "parameterPath": "messageId",
                "sourceKind": "constant",
                "constant": constant,
            }],
        })


@pytest.mark.parametrize("bad_field", ["", "1bad", "a.b", "={{ $json.id }}", "a" * 65])
def test_runtime_binding_rejects_invalid_field_reference_name(bad_field):
    with pytest.raises(ValidationError, match="valid field name"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.gmail",
            "allowedVersions": [2.2],
            "parameterBindings": [{
                "parameterPath": "messageId",
                "sourceKind": "field_reference",
                "sourceField": bad_field,
            }],
        })


def test_runtime_binding_rejects_invalid_or_duplicate_output_fields():
    with pytest.raises(ValidationError, match="invalid outputFields entry"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.gmail",
            "allowedVersions": [2.2],
            "outputFields": ["a.b"],
        })
    with pytest.raises(ValidationError, match="duplicate outputFields entry"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.gmail",
            "allowedVersions": [2.2],
            "outputFields": ["id", "id"],
        })
