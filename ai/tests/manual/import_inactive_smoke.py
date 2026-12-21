import json
import os
import subprocess
import sys

from teachonce_ai.contracts.build_result import N8nWorkflowCandidate
from teachonce_ai.runtime import LocalN8nCliRuntime

WORKFLOW = N8nWorkflowCandidate.model_validate({
    "name": "TeachOnce inactive smoke",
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
    "settings": {},
    "nodeGroups": [],
    "connections": {
        "Manual Trigger": {
            "main": [[{"node": "No Operation", "type": "main", "index": 0}]]
        }
    },
})


def main() -> int:
    if os.getenv("TEACHONCE_RUN_DOCKER_SMOKE") != "1":
        return 0

    health = subprocess.run(
        ["docker", "exec", "n8n", "wget", "-qO-", "http://localhost:5678/healthz"],
        capture_output=True,
        check=False,
        text=True,
    )
    if health.returncode or json.loads(health.stdout) != {"status": "ok"}:
        return 1

    result = LocalN8nCliRuntime().import_inactive(WORKFLOW)
    if result.imported:
        return 0
    print(result.diagnostics, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
