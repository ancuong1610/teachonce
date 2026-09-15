import re


def _node_name(node_type):
    name = node_type.rsplit(".", 1)[-1]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def workflow_payload(workflow, raw_ref):
    node_names = [_node_name(node["type"]) for node in workflow.get("nodes") or [] if node.get("type")]
    trigger = next((name for name in node_names if name.endswith("_trigger")), "")
    integrations = sorted({name.removesuffix("_trigger") for name in node_names})

    return {
        "name": workflow.get("name") or "",
        "description": workflow.get("description") or "",
        "trigger": trigger,
        "integrations": integrations,
        "node_count": len(workflow.get("nodes") or []),
        "raw_ref": raw_ref,
    }
