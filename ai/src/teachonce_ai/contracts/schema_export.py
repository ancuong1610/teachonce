import json
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from .build_result import BuildCandidate, BuildResult
from .clarification import ClarificationQuestion
from .interaction_packet import InteractionPacket
from .n8n_artifact import N8nArtifact
from .process_draft import ProcessDraft
from .workflow_ir import WorkflowIR


@dataclass(frozen=True)
class SchemaDefinition:
    filename: str
    contract_version: str
    model: type[BaseModel]


SCHEMAS = (
    SchemaDefinition("interaction-packet.schema.json", "1.0.0", InteractionPacket),
    SchemaDefinition("process-draft.schema.json", "1.0.0", ProcessDraft),
    SchemaDefinition("clarification.schema.json", "1.0.0", ClarificationQuestion),
    SchemaDefinition("workflow-ir.schema.json", "1.0.0", WorkflowIR),
    SchemaDefinition("n8n-artifact.schema.json", "1.0.0", N8nArtifact),
    SchemaDefinition("build-candidate.schema.json", "2.0.0", BuildCandidate),
    SchemaDefinition("build-result.schema.json", "2.0.0", BuildResult),
)


def export_schemas(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for definition in SCHEMAS:
        schema = definition.model.model_json_schema(mode="validation")
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = (
            f"https://teachonce.dev/schemas/{definition.contract_version}/"
            f"{definition.filename}"
        )
        path = output_dir / definition.filename
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    export_schemas(Path(__file__).parents[3] / "schemas")
