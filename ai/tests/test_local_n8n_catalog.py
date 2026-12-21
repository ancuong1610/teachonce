import json
from copy import deepcopy
from pathlib import Path

import pytest

from teachonce_ai.adapters.local_n8n_catalog import LocalN8nCatalog, _safe_properties
from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters

EXPORTED_NODES = [
    {
        "name": "n8n-nodes-base.gmailTrigger",
        "version": [1, 2],
        "displayName": "Gmail Trigger",
        "description": "Starts when a new Gmail message arrives",
        "group": ["trigger"],
        "properties": [{"name": "pollTimes"}],
    },
    {
        "name": "n8n-nodes-base.noOp",
        "version": 1,
        "displayName": "No Operation",
        "description": "Pass items through unchanged",
        "group": ["transform"],
        "properties": [{"name": "keep"}],
    },
]


class ExportingRunner:
    def __init__(self, exported_nodes):
        self.commands = []
        self.exported_nodes = exported_nodes

    def __call__(self, command):
        if command[-1] == "--version":
            return {"returncode": 0, "stdout": "2.38.7\n", "stderr": ""}
        self.commands.append(command)
        if command[:2] == ["docker", "cp"]:
            Path(command[3]).write_text(json.dumps(self.exported_nodes), encoding="utf-8")
        return {"returncode": 0, "stdout": "", "stderr": ""}


def catalog_with_exported_nodes():
    return LocalN8nCatalog(ExportingRunner(EXPORTED_NODES))


def test_search_returns_the_exact_exported_node_type():
    catalog = catalog_with_exported_nodes()

    assert [node.node_type for node in catalog.search_nodes("gmail")] == [
        "n8n-nodes-base.gmailTrigger"
    ]


def test_searches_exported_descriptions_and_groups_case_insensitively():
    catalog = catalog_with_exported_nodes()

    assert [node.node_type for node in catalog.search_nodes("UNCHANGED")] == [
        "n8n-nodes-base.noOp"
    ]
    assert [node.node_type for node in catalog.search_nodes("TRIGGER")] == [
        "n8n-nodes-base.gmailTrigger"
    ]


def test_catalog_refresh_exports_copies_and_removes_the_container_file():
    runner = ExportingRunner(EXPORTED_NODES)

    catalog = LocalN8nCatalog(runner)

    assert catalog.catalog.node_count == 2
    assert len(catalog.catalog.catalog_hash) == 64
    export_path = runner.commands[0][-1].removeprefix("--output=")
    assert export_path.startswith("/tmp/teachonce-nodes-")
    assert runner.commands[0] == [
        "docker",
        "exec",
        "n8n",
        "n8n",
        "export:nodes",
        f"--output={export_path}",
    ]
    assert runner.commands[1][:3] == ["docker", "cp", f"n8n:{export_path}"]
    assert runner.commands[2] == [
        "docker",
        "exec",
        "--user",
        "root",
        "n8n",
        "rm",
        "-f",
        export_path,
    ]


def test_validation_rejects_unknown_node_type():
    catalog = catalog_with_exported_nodes()

    result = catalog.validate_node('{"type":"n8n-nodes-base.unknown","typeVersion":1}')

    assert result.valid is False
    assert result.errors == ["Unknown node type"]


def test_catalog_excludes_credential_metadata_from_node_definitions():
    exported = EXPORTED_NODES + [{
        "name": "n8n-nodes-base.credentials",
        "version": 1,
        "displayName": "Credentials",
        "description": "Test node",
        "group": ["transform"],
        "properties": [{"name": "apiKey"}, {"name": "safeOption"}],
    }]

    catalog = LocalN8nCatalog(ExportingRunner(exported))

    assert catalog.get_node_definition("n8n-nodes-base.credentials").properties == [
        {"name": "safeOption"}
    ]


def test_catalog_retains_safe_resource_locator_when_nested_metadata_is_sensitive():
    properties = _safe_properties([{
        "name": "documentId",
        "type": "resourceLocator",
        "credential": {"token": "not-exported"},
    }])

    assert properties == [{"name": "documentId", "type": "resourceLocator"}]


def test_accepts_exported_version_display_condition():
    schema = [{
        "name": "maxResults",
        "type": "number",
        "displayOptions": {"show": {"@version": [{"_cnd": {"gte": 1.4}}]}},
    }]

    assert validate_parameters(schema, {"maxResults": 10}, 1.4) == []


def test_accepts_resource_mapper_mapping():
    schema = [{"name": "columns", "type": "resourceMapper"}]

    assert validate_parameters(schema, {
        "columns": {"mappingMode": "defineBelow", "value": {"Vendor": "vendor_name"}}
    }, 4.7) == []


def test_validation_rejects_unavailable_versions_and_unknown_parameters():
    catalog = catalog_with_exported_nodes()

    version_result = catalog.validate_node(
        '{"type":"n8n-nodes-base.gmailTrigger","typeVersion":3}'
    )
    parameter_result = catalog.validate_node(
        '{"type":"n8n-nodes-base.gmailTrigger","typeVersion":1,'
        '"parameters":{"unknown":true}}'
    )

    assert version_result.errors == ["Unavailable node version"]
    assert parameter_result.errors == ["Unknown parameter: unknown"]


def test_workflow_validation_rejects_invalid_graphs_and_node_candidates():
    catalog = catalog_with_exported_nodes()

    non_list = catalog.validate_workflow('{"nodes":{}}')
    unknown_source = catalog.validate_workflow(
        '{"nodes":[],"connections":{"missing":{"main":[]}}}'
    )
    unknown_target = catalog.validate_workflow(
        '{"nodes":[{"name":"Start","type":"n8n-nodes-base.gmailTrigger",'
        '"typeVersion":1}],"connections":{"Start":{"main":'
        '[[{"node":"missing","type":"main","index":0}]]}}}'
    )
    invalid_node = catalog.validate_workflow(
        '{"nodes":[{"name":"Start","type":"n8n-nodes-base.unknown",'
        '"typeVersion":1}],"connections":{}}'
    )

    assert non_list.errors == ["Workflow nodes must be a list"]
    assert unknown_source.errors == ["Unknown connection source: missing"]
    assert unknown_target.errors == ["Unknown connection target: missing"]
    assert invalid_node.errors == ["Unknown node type"]


def rich_catalog():
    exported = deepcopy(EXPORTED_NODES)
    exported[1]["properties"] = [
        {"name": "mode", "type": "options", "default": "read",
         "options": [{"name": "Read", "value": "read"}, {"name": "Write", "value": "write"}]},
        {"name": "enabled", "type": "boolean", "default": False},
        {"name": "settings", "type": "collection", "default": {}, "options": [
            {"name": "limit", "type": "number", "typeOptions": {"minValue": 1}, "default": 1}
        ]},
        {"name": "destination", "type": "string", "required": True,
         "displayOptions": {"show": {"mode": ["write"]}}},
        {"name": "password", "type": "string", "typeOptions": {"password": True}},
    ]
    return LocalN8nCatalog(ExportingRunner(exported))


def test_grounding_retains_types_options_and_nested_schema():
    props = rich_catalog().get_node_definition("n8n-nodes-base.noOp").properties
    assert props[0]["options"][1]["value"] == "write"
    assert props[2]["options"][0]["typeOptions"] == {"minValue": 1}
    assert props[3]["displayOptions"] == {"show": {"mode": ["write"]}}
    assert all(prop["name"] != "password" for prop in props)


@pytest.mark.parametrize("parameters", [
    {"enabled": "yes"}, {"mode": "invented"}, {"settings": {"limit": "ten"}},
    {"settings": {"limit": 0}}, {"settings": {"invented": 1}}, {"mode": "write"},
    {"enabled": "={{ $json.enabled }}"},
])
def test_rejects_invalid_parameter_values(parameters):
    result = rich_catalog().validate_node(json.dumps({
        "type": "n8n-nodes-base.noOp", "typeVersion": 1, "parameters": parameters,
    }))
    assert result.valid is False
    assert result.errors


def test_accepts_valid_nested_values_and_conditional_required_field():
    assert rich_catalog().validate_node(json.dumps({
        "type": "n8n-nodes-base.noOp", "typeVersion": 1,
        "parameters": {"mode": "write", "destination": "Orders", "settings": {"limit": 5}},
    })).valid


@pytest.mark.parametrize("nodes, connections", [
    ([{"name": []}], {}), ([{"name": "Start", "type": []}], {}),
    ([{"name": "Start"}, {"name": "Start"}], {}),
    ([], {"Start": {"main": "invalid"}}),
    ([{"name": "Start"}], {"Start": {"main": [[{"node": "Start", "index": -1}]]}}),
])
def test_malformed_graph_is_rejected_without_raising(nodes, connections):
    nodes = [{"type": "n8n-nodes-base.noOp", "typeVersion": 1, **node} for node in nodes]
    result = rich_catalog().validate_workflow(json.dumps({
        "nodes": nodes, "connections": connections,
    }))
    assert result.valid is False


def test_multiple_exported_versions_are_not_overwritten():
    exported = deepcopy(EXPORTED_NODES)
    old = deepcopy(exported[1])
    old["version"] = 2
    old["properties"] = [{"name": "newOption", "type": "boolean"}]
    catalog = LocalN8nCatalog(ExportingRunner([*exported, old]))
    assert catalog.get_node_definition(old["name"]).versions == [1, 2]
    assert not catalog.validate_node(json.dumps({
        "type": old["name"], "typeVersion": 1, "parameters": {"newOption": True},
    })).valid
    assert catalog.get_node_definition(old["name"]).version_properties["1"] == [{"name": "keep"}]


def test_assignment_collection_checks_declared_value_types():
    schema = [{"name": "assignments", "type": "assignmentCollection"}]
    def params(value):
        return {"assignments": {"assignments": [
            {"id": "field_1", "name": "count", "type": "number", "value": value}
        ]}}
    assert not validate_parameters(schema, params(5), 3.5)
    assert validate_parameters(schema, params("wrong"), 3.5)


@pytest.mark.parametrize(("condition", "version", "visible"), [
    ({"gte": 4}, 4.7, True), ({"lt": 4.3}, 4.7, False),
    ({"between": {"from": 4, "to": 4.6}}, 4.7, False),
])
def test_accepts_exported_version_display_conditions(condition, version, visible):
    schema = [{
        "name": "columns",
        "type": "resourceMapper",
        "displayOptions": {"show": {"@version": [{"_cnd": condition}]}},
    }]
    parameters = {"columns": {"mappingMode": "defineBelow", "value": {}}}

    errors = validate_parameters(schema, parameters, version)

    assert errors == ([] if visible else ["Unknown parameter: columns"])


def test_resource_mapper_accepts_a_mapping_object():
    schema = [{"name": "columns", "type": "resourceMapper"}]

    assert validate_parameters(schema, {
        "columns": {"mappingMode": "defineBelow", "value": {"Vendor": "vendor_name"}}
    }, 4.7) == []


def test_resource_mapper_requires_mapping_mode_and_object_value():
    schema = [{"name": "columns", "type": "resourceMapper"}]

    assert validate_parameters(schema, {"columns": {"value": {}}}, 4.7)
    assert validate_parameters(schema, {
        "columns": {"mappingMode": "defineBelow", "value": "Vendor"}
    }, 4.7)


def test_runtime_version_mismatch_is_rejected():
    class WrongRuntime(ExportingRunner):
        def __call__(self, command):
            if command[-1] == "--version":
                return {"returncode": 0, "stdout": "9.9.9", "stderr": ""}
            return super().__call__(command)

    with pytest.raises(RuntimeError, match="runtime version"):
        LocalN8nCatalog(WrongRuntime(EXPORTED_NODES))


def test_expression_check_distinguishes_static_json_from_unverified_expressions():
    catalog = rich_catalog()
    assert catalog.check_expressions('{"parameters":{"enabled":true}}').valid
    assert catalog.check_expressions('{"parameters":{"value":"={{ $json.value }}"}}').valid
    result = catalog.check_expressions('{"parameters":{"value":"={{ $json.value + 1 }}"}}')
    assert not result.valid and result.expression_count == 1
    assert not catalog.check_expressions("invalid json").valid


def test_fixed_collection_and_unsupported_types_fail_closed():
    from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters

    schema = [{"name": "fields", "type": "fixedCollection",
               "typeOptions": {"multipleValues": True}, "options": [
                   {"name": "rows", "values": [{"name": "count", "type": "number"}]}
               ]}]
    assert not validate_parameters(schema, {"fields": {"rows": [{"count": 2}]}}, 1)
    assert validate_parameters(schema, {"fields": {"rows": [{"count": "wrong"}]}}, 1)
    assert validate_parameters(schema, {"fields": {"rows": {"count": 2}}}, 1)
    assert validate_parameters([{"name": "x", "type": "unimplemented"}], {"x": {}}, 1)


def test_resource_locator_accepts_only_static_value_dictionary():
    from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters

    schema = [{"name": "documentId", "type": "resourceLocator"}]

    assert not validate_parameters(schema, {"documentId": {"value": ""}}, 1)
    assert validate_parameters(schema, {"documentId": {"value": "=expression"}}, 1)
    assert validate_parameters(schema, {"documentId": {"mode": "id", "value": ""}}, 1)


def test_display_condition_between_matches_n8n_version_range():
    from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters

    schema = [{
        "name": "legacyOption",
        "type": "string",
        "displayOptions": {"show": {"@version": [{"_cnd": {"between": {"from": 4, "to": 4.6}}}]}},
    }]

    assert not validate_parameters(schema, {"legacyOption": "value"}, 4.5)
    assert validate_parameters(schema, {"legacyOption": "value"}, 4.7)


def test_display_condition_lt_matches_n8n_version_range():
    from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters

    schema = [{
        "name": "legacyOption",
        "type": "string",
        "displayOptions": {"show": {"@version": [{"_cnd": {"lt": 4.3}}]}},
    }]

    assert not validate_parameters(schema, {"legacyOption": "value"}, 4.2)
    assert validate_parameters(schema, {"legacyOption": "value"}, 4.3)


def test_field_reference_is_only_allowed_expression_form():
    from teachonce_ai.adapters.n8n_parameter_validation import expressions
    from teachonce_ai.field_references import is_field_reference, render_field_reference

    schema = [{"name": "messageId", "type": "string", "required": True}]
    ref = render_field_reference("id")
    assert ref == "={{ $json.id }}"
    assert is_field_reference(ref)
    assert is_field_reference("={{ $json.internalDate }}")
    assert validate_parameters(schema, {"messageId": ref}, 2.2) == []
    assert expressions({"messageId": ref}) == []

    for bad_expr in [
        "={{$json.id}}",
        "={{ $json.id }} ",
        "={{ $json.a.b }}",
        "={{ $json.id + 1 }}",
        "={{ $('x').item.json.id }}",
        "={{ $json.1bad }}",
        "={{ $json." + "a" * 65 + " }}",
        "=foo",
    ]:
        assert not is_field_reference(bad_expr)
        assert validate_parameters(schema, {"messageId": bad_expr}, 2.2)
        assert expressions({"messageId": bad_expr}) == [bad_expr]


def test_catalog_check_expressions_and_validate_node_accept_only_field_references():
    nodes = [
        {
            "name": "n8n-nodes-base.set",
            "version": 3.4,
            "displayName": "Set",
            "group": ["transform"],
            "properties": [
                {"name": "assignments", "type": "assignmentCollection"},
                {"name": "mode", "type": "options", "options": [{"value": "manual"}]},
                {"name": "includeOtherFields", "type": "boolean"},
            ],
        },
    ]
    catalog = LocalN8nCatalog(ExportingRunner(nodes))

    valid_node = {
        "type": "n8n-nodes-base.set",
        "typeVersion": 3.4,
        "parameters": {
            "mode": "manual",
            "includeOtherFields": False,
            "assignments": {
                "assignments": [
                    {"name": "From", "value": "={{ $json.From }}", "type": "string"},
                ]
            },
        },
    }
    assert catalog.validate_node(json.dumps(valid_node)).valid
    assert catalog.check_expressions(json.dumps(valid_node)).valid

    invalid_node = {
        "type": "n8n-nodes-base.set",
        "typeVersion": 3.4,
        "parameters": {
            "mode": "manual",
            "includeOtherFields": False,
            "assignments": {
                "assignments": [
                    {"name": "From", "value": "={{ $json.From + '!' }}", "type": "string"},
                ]
            },
        },
    }
    assert not catalog.validate_node(json.dumps(invalid_node)).valid
    assert not catalog.check_expressions(json.dumps(invalid_node)).valid


def test_catalog_uses_configured_container_name(monkeypatch):
    runner = ExportingRunner(EXPORTED_NODES)
    monkeypatch.setenv("TEACHONCE_N8N_CONTAINER", "teachonce-trial-n8n")

    LocalN8nCatalog(runner)

    assert runner.commands[0][2] == "teachonce-trial-n8n"
    assert runner.commands[1][2].startswith("teachonce-trial-n8n:/tmp/")
    assert runner.commands[2][4] == "teachonce-trial-n8n"


def test_catalog_explicit_container_overrides_env(monkeypatch):
    runner = ExportingRunner(EXPORTED_NODES)
    monkeypatch.setenv("TEACHONCE_N8N_CONTAINER", "from-env")

    LocalN8nCatalog(runner, container="explicit-n8n")

    assert runner.commands[0][2] == "explicit-n8n"
    assert runner.commands[1][2].startswith("explicit-n8n:/tmp/")
    assert runner.commands[2][4] == "explicit-n8n"
