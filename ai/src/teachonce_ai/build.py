import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .contracts.build_result import (
    BuildCandidate,
    BuildContext,
    BuildDiagnostic,
    BuildProvenance,
    BuildResult,
    BuildSource,
    ImplementationReport,
    StepImplementation,
)
from .contracts.common import reject_secret_payload
from .contracts.runtime_profile import TargetRuntimeProfile
from .contracts.workflow_ir_v2 import ConfirmedWorkflowIR, confirmed_ir_hash
from .minimal_checker import MINIMAL_CHECKER_VERSION, check_workflow
from .ports import MCP_TOOL_CONTRACT_VERSION, StructuredModelPort

BUILD_AGENT_VERSION = "1.0.0"
BUILD_PROMPT_VERSION = "1.0.0"
BUILD_SKILL_VERSION = "1.0.0"
MAX_OUTPUT_TOKENS = 8_000
_PROMPT = "Generate a credential-free inactive n8n workflow candidate for the confirmed IR."


class BuildService:
    def __init__(self, model: StructuredModelPort, skill_text: str):
        self.model = model
        self.skill_text = skill_text

    def build(
        self,
        ir: ConfirmedWorkflowIR,
        profile: TargetRuntimeProfile,
        context: BuildContext,
        *,
        build_id: str,
    ) -> BuildResult:
        provenance = _provenance(self.model.model_id, self.skill_text, profile, context)
        source = BuildSource(
            workflow_id=ir.workflow_id,
            workflow_revision=ir.revision,
            confirmed_ir_hash=confirmed_ir_hash(ir),
            confirmation_id=ir.source.confirmation_id,
        )
        request = {
            "prompt": _PROMPT,
            "skill": self.skill_text,
            "confirmedIrHash": source.confirmed_ir_hash,
            "ir": ir.model_dump(mode="json", by_alias=True, exclude_none=False),
            "profile": profile.model_dump(mode="json", by_alias=True, exclude_none=False),
        }
        try:
            reject_secret_payload(request)
            response = self.model.generate(request, max_output_tokens=MAX_OUTPUT_TOKENS)
            candidate = BuildCandidate.model_validate(response)
            _require_valid_report(candidate.report, ir, candidate.workflow.nodes)
        except Exception:
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [
                    BuildDiagnostic(
                        severity="error",
                        code="BUILD_CANDIDATE_INVALID",
                        message="Candidate failed contract validation",
                    )
                ],
            )

        diagnostics = [
            *candidate.diagnostics,
            *check_workflow(
                candidate.workflow.model_dump(mode="json", by_alias=True, exclude_none=False),
                profile,
            ),
        ]
        if any(diagnostic.severity == "error" for diagnostic in diagnostics):
            return _failed_result(
                build_id, source, provenance, candidate.report, diagnostics
            )
        return BuildResult(
            schema_version="2.0.0",
            build_id=build_id,
            source=source,
            status="IMPORTABLE_DRAFT",
            workflow=candidate.workflow,
            connection_slots=candidate.connection_slots,
            report=candidate.report,
            diagnostics=diagnostics,
            provenance=provenance,
            importable=True,
            executable=False,
        )


def _require_valid_report(
    report: ImplementationReport,
    ir: ConfirmedWorkflowIR,
    workflow_nodes: list[dict[str, Any]],
) -> None:
    if {step.ir_step_id for step in report.steps} != {step.step_id for step in ir.steps}:
        raise ValueError("implementation report does not cover exactly the IR steps")
    node_ids = {
        node["id"]
        for node in workflow_nodes
        if isinstance(node.get("id"), str)
    }
    for step in report.steps:
        if step.status == "implemented":
            if not step.node_ids:
                raise ValueError("implemented report step must contain a node ID")
            if set(step.node_ids) - node_ids:
                raise ValueError("implemented report node ID is missing from workflow")
        if step.status == "unsupported" and step.node_ids:
            raise ValueError("unsupported report step must not contain node IDs")


def _incomplete_report(ir: ConfirmedWorkflowIR) -> ImplementationReport:
    steps = [
        StepImplementation(ir_step_id=step.step_id, status="incomplete") for step in ir.steps
    ]
    return ImplementationReport(
        total_ir_steps=len(steps),
        implemented_steps=0,
        incomplete_steps=len(steps),
        unsupported_steps=0,
        steps=steps,
    )


def _failed_result(
    build_id: str,
    source: BuildSource,
    provenance: BuildProvenance,
    report: ImplementationReport,
    diagnostics: list[BuildDiagnostic],
) -> BuildResult:
    return BuildResult(
        schema_version="2.0.0",
        build_id=build_id,
        source=source,
        status="BUILD_FAILED",
        workflow=None,
        connection_slots=[],
        report=report,
        diagnostics=diagnostics,
        provenance=provenance,
        importable=False,
        executable=False,
    )


def _provenance(
    model_id: str,
    skill_text: str,
    profile: TargetRuntimeProfile,
    context: BuildContext,
) -> BuildProvenance:
    return BuildProvenance(
        model_id=model_id,
        build_agent_version=BUILD_AGENT_VERSION,
        prompt_version=BUILD_PROMPT_VERSION,
        prompt_hash=_sha256(_PROMPT),
        skill_version=BUILD_SKILL_VERSION,
        skill_hash=_sha256(skill_text),
        corpus_versions=[context.corpus_version],
        retrieved_source_ids=[],
        retrieved_template_ids=[],
        mcp_tool_contract_version=MCP_TOOL_CONTRACT_VERSION,
        mcp_metadata_version="not-used",
        target_profile_version=profile.profile_version,
        checker_version=MINIMAL_CHECKER_VERSION,
        prohibited_policy_version=profile.prohibited_policy_version,
        prohibited_policy_hash=_canonical_hash({
            "prohibitedNodeTypes": profile.prohibited_node_types,
            "prohibitedOperations": [
                rule.model_dump(mode="json", by_alias=True)
                for rule in profile.prohibited_operations
            ],
        }),
    )


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _canonical_hash(value: Mapping[str, Any]) -> str:
    return _sha256(json.dumps(value, sort_keys=True, separators=(",", ":")))
