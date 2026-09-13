import hashlib
import json
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from .adapters.openrouter import OpenRouterAdapterError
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
from .ports import (
    MCP_TOOL_CONTRACT_VERSION,
    CapabilityCatalogSnapshot,
    ReadOnlyN8nMcpPort,
    StructuredModelPort,
)
from .review_profile import BindingResolutionError, resolve_n8n_bindings

BUILD_AGENT_VERSION = "1.1.0"
BUILD_PROMPT_VERSION = "1.1.0"
BUILD_SKILL_VERSION = "1.0.0"
MAX_OUTPUT_TOKENS = 8_000
_PROMPT = (
    "Generate a credential-free inactive n8n workflow candidate for the confirmed IR. "
    "Use nodeDefinitions and the versionProperties for the chosen typeVersion. "
    "Every workflow node must include a unique id, unique name, type, typeVersion, position, "
    "and parameters. "
    "connections must be an object keyed by source node name, for example "
    '{"Source":{"main":[[{"node":"Target","type":"main","index":0}]]}}. '
    "Use static configuration only; runtime expressions and dynamic resource values "
    "cannot be verified by this local validator."
)


class BuildService:
    def __init__(
        self, model: StructuredModelPort, skill_text: str, mcp: ReadOnlyN8nMcpPort
    ):
        self.model = model
        self.skill_text = skill_text
        self.mcp = mcp

    def build(
        self,
        ir: ConfirmedWorkflowIR,
        profile: TargetRuntimeProfile,
        context: BuildContext,
        *,
        build_id: str,
        capability_catalog: CapabilityCatalogSnapshot | None = None,
    ) -> BuildResult:
        provenance = _provenance(self.model.model_id, self.skill_text, profile, context)
        source = BuildSource(
            workflow_id=ir.workflow_id,
            workflow_revision=ir.revision,
            confirmed_ir_hash=confirmed_ir_hash(ir),
            confirmation_id=ir.source.confirmation_id,
        )
        try:
            catalog = self.mcp.catalog
            if not catalog.catalog_hash or catalog.runtime_version != profile.runtime_version:
                raise ValueError("Invalid catalog snapshot")
            if (
                capability_catalog
                and ir.source.catalog_version != capability_catalog.catalog_version
            ):
                raise BindingResolutionError(
                    "CAPABILITY_CATALOG_VERSION_DRIFT",
                    "Confirmed IR capability catalog version does not match build catalog",
                )
            provenance = provenance.model_copy(update={
                "mcp_metadata_version": self.mcp.metadata_version,
                "mcp_catalog_hash": catalog.catalog_hash,
            })
            node_definitions, resolved_bindings = _node_definitions(
                ir, self.mcp, profile, capability_catalog
            )
        except BindingResolutionError as error:
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [BuildDiagnostic(severity="error", code=error.code, message=str(error))],
            )
        except _McpBuildError as error:
            return _failed_result(
                build_id, source, provenance, _incomplete_report(ir), [error.diagnostic]
            )
        except Exception:
            return _failed_result(
                build_id, source, provenance, _incomplete_report(ir), [BuildDiagnostic(
                    severity="error", code="MCP_DISCOVERY_FAILED",
                    message="MCP catalog discovery failed",
                )],
            )
        provenance = provenance.model_copy(update={
            "mcp_node_type_ids": [definition["nodeType"] for definition in node_definitions]
        })
        request = {
            "prompt": _PROMPT,
            "skill": self.skill_text,
            "confirmedIrHash": source.confirmed_ir_hash,
            "ir": ir.model_dump(mode="json", by_alias=True, exclude_none=False),
            "profile": profile.model_dump(mode="json", by_alias=True, exclude_none=False),
            "nodeDefinitions": node_definitions,
            "outputSchema": BuildCandidate.model_json_schema(),
        }
        try:
            reject_secret_payload(request)
            response = self.model.generate(request, max_output_tokens=MAX_OUTPUT_TOKENS)
            candidate = BuildCandidate.model_validate(response)
            _require_valid_report(candidate.report, ir, candidate.workflow.nodes)
            _require_review_node_bindings(candidate, ir, resolved_bindings)
        except _CapabilityBindingError:
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [BuildDiagnostic(
                    severity="error",
                    code="BUILD_CAPABILITY_BINDING_MISMATCH",
                    message="Candidate node does not match its capability binding",
                    path="/report/steps/nodeIds",
                )],
            )
        except _CandidateReportError as error:
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [BuildDiagnostic(
                    severity="error",
                    code="BUILD_CANDIDATE_REPORT_INVALID",
                    message="Candidate implementation report is invalid",
                    path=error.path,
                )],
            )
        except ValidationError as error:
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                _candidate_diagnostics(error),
            )
        except Exception as error:
            message = (
                str(error)
                if isinstance(error, OpenRouterAdapterError)
                else f"Candidate failed contract validation: {type(error).__name__}"
            )
            return _failed_result(
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [BuildDiagnostic(
                    severity="error",
                    code="BUILD_CANDIDATE_INVALID",
                    message=message,
                )],
            )

        diagnostics = [*candidate.diagnostics]
        for node in candidate.workflow.nodes:
            try:
                result = self.mcp.validate_node(json.dumps(node, sort_keys=True))
            except Exception:
                diagnostics.append(BuildDiagnostic(
                    severity="error",
                    code="MCP_NODE_VALIDATION_FAILED",
                    message="MCP node validation failed",
                ))
                continue
            if not result.valid or result.errors:
                diagnostics.append(BuildDiagnostic(
                    severity="error",
                    code="MCP_NODE_VALIDATION_FAILED",
                    message=_mcp_message(result.errors, "MCP rejected a workflow node"),
                ))
        try:
            workflow_validation = self.mcp.validate_workflow(
                candidate.workflow.model_dump_json(by_alias=True, exclude_none=False)
            )
        except Exception:
            diagnostics.append(BuildDiagnostic(
                severity="error",
                code="MCP_WORKFLOW_VALIDATION_FAILED",
                message="MCP workflow validation failed",
            ))
        else:
            if not workflow_validation.valid or workflow_validation.errors:
                diagnostics.append(BuildDiagnostic(
                    severity="error",
                    code="MCP_WORKFLOW_VALIDATION_FAILED",
                    message=_mcp_message(workflow_validation.errors, "MCP rejected the workflow"),
                ))
        diagnostics.extend([
            *check_workflow(
                candidate.workflow.model_dump(mode="json", by_alias=True, exclude_none=False),
                profile,
            ),
        ])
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
        raise _CandidateReportError("/report/steps")
    node_ids = {
        node["id"]
        for node in workflow_nodes
        if isinstance(node.get("id"), str)
    }
    for step in report.steps:
        if step.status == "implemented":
            if not step.node_ids:
                raise _CandidateReportError("/report/steps/nodeIds")
            if set(step.node_ids) - node_ids:
                raise _CandidateReportError("/report/steps/nodeIds")
        if step.status == "unsupported" and step.node_ids:
            raise _CandidateReportError("/report/steps/nodeIds")


def _require_review_node_bindings(
    candidate: BuildCandidate,
    ir: ConfirmedWorkflowIR,
    bindings: Mapping[tuple[str, str], tuple[str, tuple[int | float, ...]]],
) -> None:
    if not bindings:
        return
    node_types = {node["id"]: node.get("type") for node in candidate.workflow.nodes}
    node_versions = {node["id"]: node.get("typeVersion") for node in candidate.workflow.nodes}
    reported_node_ids = {
        node_id
        for step in candidate.report.steps
        if step.status == "implemented"
        for node_id in step.node_ids
    }
    if reported_node_ids != set(node_types):
        raise _CapabilityBindingError
    for step in candidate.report.steps:
        if step.status != "implemented":
            continue
        ir_step = next(
            ir_step
            for ir_step in ir.steps
            if ir_step.step_id == step.ir_step_id
        )
        expected = bindings.get((ir_step.capability, ir_step.capability_version))
        if expected is None:
            raise _CapabilityBindingError
        expected_type, allowed_versions = expected
        if any(
            node_types.get(node_id) != expected_type
            or node_versions.get(node_id) not in allowed_versions
            for node_id in step.node_ids
        ):
            raise _CapabilityBindingError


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


def _candidate_diagnostics(error: ValidationError) -> list[BuildDiagnostic]:
    diagnostics = []
    for item in error.errors(include_url=False, include_context=False, include_input=False)[:20]:
        location = item.get("loc", [])
        path = "/" + "/".join(str(part) for part in location) if location else None
        diagnostics.append(BuildDiagnostic(
            severity="error",
            code="BUILD_CANDIDATE_INVALID",
            message="Candidate failed contract validation",
            path=path,
        ))
    return diagnostics or [BuildDiagnostic(
        severity="error",
        code="BUILD_CANDIDATE_INVALID",
        message="Candidate failed contract validation",
    )]


def _mcp_message(errors: list[str], fallback: str) -> str:
    return fallback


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
        mcp_metadata_version="unavailable",
        mcp_catalog_hash="",
        mcp_node_type_ids=[],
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


class _McpBuildError(Exception):
    def __init__(self, code: str, message: str):
        self.diagnostic = BuildDiagnostic(severity="error", code=code, message=message)


class _CandidateReportError(ValueError):
    def __init__(self, path: str):
        self.path = path


class _CapabilityBindingError(ValueError):
    pass


def _node_definitions(
    ir: ConfirmedWorkflowIR,
    mcp: ReadOnlyN8nMcpPort,
    profile: TargetRuntimeProfile,
    capability_catalog: CapabilityCatalogSnapshot | None,
) -> tuple[
    list[dict[str, Any]],
    dict[tuple[str, str], tuple[str, tuple[int | float, ...]]],
]:
    definitions = {}
    resolved_bindings = {}
    if profile.artifact_mode == "review":
        if capability_catalog is None:
            raise BindingResolutionError(
                "MCP_NODE_UNRESOLVED", "Review build requires a capability catalog"
            )
        resolved = resolve_n8n_bindings(
            capability_catalog,
            mcp,
            {(step.capability, step.capability_version) for step in ir.steps},
        )
        resolved_bindings = {
            capability_pair: (node_type, tuple(versions))
            for capability_pair, (node_type, _, versions) in resolved.items()
        }
        profile_bindings = {
            binding.capability_id: binding.node_type
            for binding in profile.review_node_bindings
        }
        if any(
            profile_bindings.get(capability_pair[0]) != node_type
            for capability_pair, (node_type, _) in resolved_bindings.items()
        ):
            raise BindingResolutionError(
                "MCP_NODE_UNRESOLVED", "Review profile does not match catalog bindings"
            )
        for node_type, definition, versions in resolved.values():
            definitions[node_type] = definition.model_copy(update={"versions": versions})
    for step in ir.steps:
        try:
            if profile.artifact_mode == "review":
                continue
            else:
                matches = mcp.search_nodes(step.capability)
            if not matches and "." in step.capability:
                matches = mcp.search_nodes(step.capability.rsplit(".", 1)[1])
        except _McpBuildError:
            raise
        except Exception as error:
            raise _McpBuildError("MCP_DISCOVERY_FAILED", "MCP node discovery failed") from error
        if not matches:
            raise _McpBuildError("MCP_NODE_UNRESOLVED", "No MCP node matches an IR capability")
        for match in matches:
            if match.node_type in definitions:
                continue
            try:
                definitions[match.node_type] = mcp.get_node_definition(match.node_type)
                if definitions[match.node_type].node_type != match.node_type:
                    raise ValueError("Mismatched node definition")
            except Exception as error:
                raise _McpBuildError("MCP_DISCOVERY_FAILED", "MCP node discovery failed") from error
    return [
        definition.model_dump(mode="json", by_alias=True)
        for _, definition in sorted(definitions.items())
    ], resolved_bindings


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _canonical_hash(value: Mapping[str, Any]) -> str:
    return _sha256(json.dumps(value, sort_keys=True, separators=(",", ":")))
