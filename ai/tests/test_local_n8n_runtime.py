from copy import deepcopy

import pytest

from teachonce_ai.contracts.build_result import N8nWorkflowCandidate
from teachonce_ai.runtime import LocalN8nCliRuntime

SAFE_WORKFLOW = {
    "name": "Manual trigger draft",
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
}


class RecordingRunner:
    def __init__(self, responses):
        self.commands = []
        self.responses = iter(responses)

    def __call__(self, command):
        self.commands.append(command)
        return next(self.responses)


def completed(stdout="", returncode=0, stderr=""):
    return {"stdout": stdout, "stderr": stderr, "returncode": returncode}


def workflow(payload=SAFE_WORKFLOW):
    return N8nWorkflowCandidate.model_validate(payload)


def test_imports_canonical_inactive_candidate_without_activating_it():
    runner = RecordingRunner([
        completed("2.38.7\n"),
        completed(),
        completed(),
        completed(),
        completed(),
    ])

    result = LocalN8nCliRuntime(runner).import_inactive(workflow())

    assert result.imported is True
    assert result.diagnostics == []
    assert runner.commands[0] == ["docker", "exec", "n8n", "n8n", "--version"]
    assert runner.commands[1][:2] == ["docker", "cp"]
    assert runner.commands[1][3].startswith("n8n:/tmp/teachonce-")
    assert runner.commands[2] == [
        "docker",
        "exec",
        "--user",
        "root",
        "n8n",
        "chown",
        "node:node",
        runner.commands[1][3].split(":", 1)[1],
    ]
    assert runner.commands[3] == [
        "docker",
        "exec",
        "n8n",
        "n8n",
        "import:workflow",
        f"--input={runner.commands[1][3].split(':', 1)[1]}",
    ]
    assert "--activeState" not in runner.commands[3]
    assert runner.commands[4] == [
        "docker",
        "exec",
        "--user",
        "root",
        "n8n",
        "rm",
        "-f",
        runner.commands[1][3].split(":", 1)[1],
    ]


def test_rejects_an_active_candidate_before_calling_docker():
    runner = RecordingRunner([])
    candidate = deepcopy(SAFE_WORKFLOW)
    candidate["active"] = True

    result = LocalN8nCliRuntime(runner).import_inactive(
        N8nWorkflowCandidate.model_construct(**candidate)
    )

    assert result.imported is False
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["WORKFLOW_ACTIVE"]
    assert runner.commands == []


def test_rejects_an_unsafe_candidate_before_calling_docker():
    runner = RecordingRunner([])
    candidate = deepcopy(SAFE_WORKFLOW)
    candidate["nodes"][1]["type"] = "n8n-nodes-base.executeCommand"

    result = LocalN8nCliRuntime(runner).import_inactive(workflow(candidate))

    assert result.imported is False
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["NODE_TYPE_PROHIBITED"]
    assert runner.commands == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("nodes", [{"apiKey": "sk-abcdefghijklmnopqrstuvwxyz"}]),
        ("meta", {"token": "not-allowed"}),
        ("tags", ["Bearer abcdefghijklmnop"]),
    ],
)
def test_direct_candidate_with_secret_content_is_rejected_before_import(field, value):
    runner = RecordingRunner([])
    candidate = deepcopy(SAFE_WORKFLOW)
    candidate[field] = value

    with pytest.raises(ValueError, match="secret-shaped payload content"):
        LocalN8nCliRuntime(runner).import_inactive(
            N8nWorkflowCandidate.model_validate(candidate)
        )

    assert runner.commands == []


@pytest.mark.parametrize(
    ("field", "value"),
    [("meta", {"token": "not-allowed"}), ("tags", ["Bearer abcdefghijklmnop"])],
)
def test_runtime_rejects_secret_content_from_preconstructed_candidate(field, value):
    runner = RecordingRunner([])
    candidate = deepcopy(SAFE_WORKFLOW)
    candidate[field] = value

    with pytest.raises(ValueError, match="secret-shaped payload content"):
        LocalN8nCliRuntime(runner).import_inactive(
            N8nWorkflowCandidate.model_construct(**candidate)
        )

    assert runner.commands == []


def test_rejects_a_wrong_container_version_before_copying_or_importing():
    runner = RecordingRunner([completed("2.38.6\n")])

    result = LocalN8nCliRuntime(runner).import_inactive(workflow())

    assert result.imported is False
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["RUNTIME_VERSION_MISMATCH"]
    assert runner.commands == [["docker", "exec", "n8n", "n8n", "--version"]]


def test_reports_import_failure_and_cleans_the_container_temporary_file():
    runner = RecordingRunner([
        completed("2.38.7\n"),
        completed(),
        completed(),
        completed(returncode=1, stderr="invalid workflow"),
        completed(),
    ])

    result = LocalN8nCliRuntime(runner).import_inactive(workflow())

    assert result.imported is False
    assert [(diagnostic.code, diagnostic.message) for diagnostic in result.diagnostics] == [
        ("RUNTIME_IMPORT_FAILED", "invalid workflow")
    ]
    assert runner.commands[-1][:7] == [
        "docker", "exec", "--user", "root", "n8n", "rm", "-f"
    ]


def test_imports_the_candidate_exposed_by_an_importable_build_result():
    from test_plan_build_pipeline import build, candidate

    build_result, _ = build(candidate())
    runner = RecordingRunner([
        completed("2.38.7\n"),
        completed(),
        completed(),
        completed(),
        completed(),
    ])

    result = LocalN8nCliRuntime(runner).import_inactive(build_result.workflow)

    assert result.imported is True


def test_reports_ownership_failure_without_importing():
    runner = RecordingRunner([
        completed("2.38.7\n"),
        completed(),
        completed(returncode=1, stderr="chown failed"),
        completed(),
    ])

    result = LocalN8nCliRuntime(runner).import_inactive(workflow())

    assert result.imported is False
    assert [(diagnostic.code, diagnostic.message) for diagnostic in result.diagnostics] == [
        ("RUNTIME_OWNERSHIP_FAILED", "chown failed")
    ]
    assert len(runner.commands) == 4


def test_runtime_uses_configured_container_name(monkeypatch):
    runner = RecordingRunner([
        completed("2.38.7\n"),
        completed(),
        completed(),
        completed(),
        completed(),
    ])
    monkeypatch.setenv("TEACHONCE_N8N_CONTAINER", "teachonce-trial-n8n")

    result = LocalN8nCliRuntime(runner).import_inactive(workflow())

    assert result.imported is True
    assert runner.commands[0][2] == "teachonce-trial-n8n"
    assert runner.commands[1][3].startswith("teachonce-trial-n8n:/tmp/")
    assert runner.commands[2][4] == "teachonce-trial-n8n"
    assert runner.commands[3][2] == "teachonce-trial-n8n"
    assert runner.commands[4][4] == "teachonce-trial-n8n"


def test_runtime_explicit_container_overrides_env(monkeypatch):
    runner = RecordingRunner([completed("2.38.6\n")])
    monkeypatch.setenv("TEACHONCE_N8N_CONTAINER", "from-env")

    result = LocalN8nCliRuntime(runner, container="explicit-n8n").import_inactive(workflow())

    assert result.imported is False
    assert runner.commands == [["docker", "exec", "explicit-n8n", "n8n", "--version"]]
