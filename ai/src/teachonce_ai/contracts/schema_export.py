import json
from pathlib import Path

from .clarification import ClarificationQuestion
from .interaction_packet import InteractionPacket
from .n8n_artifact import N8nArtifact
from .process_draft import ProcessDraft
from .workflow_ir import WorkflowIR

SCHEMAS = {
    "interaction-packet.schema.json": InteractionPacket,
    "process-draft.schema.json": ProcessDraft,
    "clarification.schema.json": ClarificationQuestion,
    "workflow-ir.schema.json": WorkflowIR,
    "n8n-artifact.schema.json": N8nArtifact,
}


def export_schemas(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for filename, model in SCHEMAS.items():
        schema = model.model_json_schema(mode="validation")
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://teachonce.dev/schemas/1.0.0/{filename}"
        path = output_dir / filename
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    export_schemas(Path(__file__).parents[3] / "schemas")
