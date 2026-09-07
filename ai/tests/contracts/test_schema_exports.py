import json
from pathlib import Path

from jsonschema.validators import Draft202012Validator

from teachonce_ai.contracts.schema_export import export_schemas

SCHEMA_FILENAMES = {
    "interaction-packet.schema.json",
    "process-draft.schema.json",
    "clarification.schema.json",
    "workflow-ir.schema.json",
    "n8n-artifact.schema.json",
}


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
    for path in export_schemas(tmp_path):
        schema = json.loads(path.read_text())
        Draft202012Validator.check_schema(schema)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"] == f"https://teachonce.dev/schemas/1.0.0/{path.name}"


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
