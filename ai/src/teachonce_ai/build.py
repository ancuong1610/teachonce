import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .adapters.n8n_parameter_validation import validate_parameters
from .contracts.build_result import (
    BuildCandidate,
    BuildContext,
    BuildDiagnostic,
    BuildPresentation,
    BuildProvenance,
    BuildResult,
    BuildSource,
    ImplementationReport,
    N8nWorkflowCandidate,
    StepImplementation,
)
from .contracts.common import reject_secret_payload
from .contracts.n8n_artifact import ConnectionSlot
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
MAX_MODEL_CALLS = 2
_PROMPT = (
    "Build an inactive, credential-free n8n workflow from confirmedWorkflowIr using only "
    "nodeDefinitions. Return the full BuildCandidate JSON. Add allowlisted technical nodes "
    "when required to convert declared data between steps. Never add credentials, expressions, "
    "Code, Execute Command, HTTP Request, activation, or unconfirmed business behavior. "
    "Use only a typeVersion listed for that exact node definition. Connection object keys and "
    "edge node values must be exact node names, never node IDs. Do not emit resource IDs, "
    "sheet IDs, column IDs, or logical resource references in parameters; represent unavailable "
    "as connectionSlots. Use exact parameter names from nodeDefinitions and omit parameters that "
    "cannot be configured without a resource lookup. Never round, truncate, or replace a "
    "typeVersion; copy an exact numeric value from the matching nodeDefinitions versions list. "
    "Every workflow node must include a unique id, unique name, type, typeVersion, position, "
    "and parameters. Every workflow must also include active=false, pinData={}, settings={}, "
    "nodeGroups=[], and connections. Preserve these fields on every repair. Use static "
    "configuration only; runtime expressions and dynamic resource values cannot be verified."
)


class BuildService:
    def __init__(self, model: StructuredModelPort, skill_text: str, mcp: ReadOnlyN8nMcpPort):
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
            provenance = provenance.model_copy(
                update={
                    "mcp_metadata_version": self.mcp.metadata_version,
                    "mcp_catalog_hash": catalog.catalog_hash,
                }
            )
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
                build_id,
                source,
                provenance,
                _incomplete_report(ir),
                [
                    BuildDiagnostic(
                        severity="error",
                        code="MCP_DISCOVERY_FAILED",
                        message="MCP catalog discovery failed",
                    )
                ],
            )
        provenance = provenance.model_copy(
            update={
                "mcp_node_type_ids": [definition["nodeType"] for definition in node_definitions]
            }
        )
        request = {
            "prompt": _PROMPT,
            "outputInstructions": "Return only a JSON object matching outputSchema.",
            "outputSchema": BuildCandidate.model_json_schema(),
            "skill": self.skill_text,
            "confirmedWorkflowIr": ir.model_dump(mode="json", by_alias=True),
            "nodeDefinitions": node_definitions,
        }
        try:
            reject_secret_payload(request)
            generated = BuildCandidate.model_validate(
                self.model.generate(request, max_output_tokens=MAX_OUTPUT_TOKENS)
            )
            candidate = CompiledReviewWorkflow(
                workflow=_ensure_node_ids(generated.workflow),
                connection_slots=generated.connection_slots,
                report=generated.report,
                diagnostics=generated.diagnostics,
            )
        except Exception:
            if profile.artifact_mode == "review" and capability_catalog is not None:
                try:
                    resolved_bindings = resolve_n8n_bindings(
                        capability_catalog,
                        self.mcp,
                        {(step.capability, step.capability_version) for step in ir.steps},
                    )
                except BindingResolutionError as error:
                    return _failed_result(
                        build_id,
                        source,
                        provenance,
                        _incomplete_report(ir),
                        [BuildDiagnostic(severity="error", code=error.code, message=str(error))],
                    )
            candidate = compile_review_workflow(ir, resolved_bindings)
        if any(diagnostic.severity == "error" for diagnostic in candidate.diagnostics):
            return _failed_result(
                build_id, source, provenance, candidate.report, candidate.diagnostics
            )

        diagnostics = self._validate_candidate(candidate, profile)
        if any(diagnostic.severity == "error" for diagnostic in diagnostics):
            try:
                repaired = BuildCandidate.model_validate(
                    self.model.generate(
                        {
                            **request,
                            "validationDiagnostics": [
                                diagnostic.model_dump(mode="json", by_alias=True)
                                for diagnostic in diagnostics
                                if diagnostic.severity == "error"
                            ],
                        },
                        max_output_tokens=MAX_OUTPUT_TOKENS,
                    )
                )
                candidate = CompiledReviewWorkflow(
                    workflow=_ensure_node_ids(repaired.workflow),
                    connection_slots=repaired.connection_slots,
                    report=repaired.report,
                    diagnostics=repaired.diagnostics,
                )
                diagnostics = self._validate_candidate(candidate, profile)
            except Exception:
                pass
        if any(diagnostic.severity == "error" for diagnostic in diagnostics):
            return _failed_result(build_id, source, provenance, candidate.report, diagnostics)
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

    def _validate_candidate(
        self, candidate: "CompiledReviewWorkflow", profile: TargetRuntimeProfile
    ) -> list[BuildDiagnostic]:
        diagnostics = [*candidate.diagnostics]
        for node in candidate.workflow.nodes:
            try:
                result = self.mcp.validate_node(json.dumps(node, sort_keys=True))
            except Exception:
                diagnostics.append(
                    BuildDiagnostic(
                        severity="error",
                        code="MCP_NODE_VALIDATION_FAILED",
                        message="MCP node validation failed",
                    )
                )
                continue
            if not result.valid or result.errors:
                diagnostics.append(
                    BuildDiagnostic(
                        severity="error",
                        code="MCP_NODE_VALIDATION_FAILED",
                        message=_mcp_message(result.errors, "MCP rejected a workflow node"),
                    )
                )
        try:
            result = self.mcp.validate_workflow(
                candidate.workflow.model_dump_json(by_alias=True, exclude_none=False)
            )
            if not result.valid or result.errors:
                diagnostics.append(
                    BuildDiagnostic(
                        severity="error",
                        code="MCP_WORKFLOW_VALIDATION_FAILED",
                        message=_mcp_message(result.errors, "MCP rejected the workflow"),
                    )
                )
        except Exception:
            diagnostics.append(
                BuildDiagnostic(
                    severity="error",
                    code="MCP_WORKFLOW_VALIDATION_FAILED",
                    message="MCP workflow validation failed",
                )
            )
        return diagnostics + check_workflow(
            candidate.workflow.model_dump(mode="json", by_alias=True, exclude_none=False), profile
        )


@dataclass
class CompiledReviewWorkflow:
    workflow: N8nWorkflowCandidate
    connection_slots: list[ConnectionSlot]
    report: ImplementationReport
    diagnostics: list[BuildDiagnostic]


def compile_review_workflow(
    ir: ConfirmedWorkflowIR,
    resolved_bindings: Mapping[tuple[str, str], tuple[Any, Any, list[int | float]]],
) -> CompiledReviewWorkflow:
    nodes = []
    slots = []
    diagnostics = []
    report_steps = []
    names = {}
    runtime_sources = {}
    for step in ir.steps:
        binding, definition, versions = resolved_bindings.get(
            (step.capability, step.capability_version), (None, None, [])
        )
        if binding is None and not versions:
            diagnostics.append(
                BuildDiagnostic(
                    severity="error",
                    code="MCP_NODE_UNRESOLVED",
                    message="No resolved MCP node binding for confirmed IR step",
                    ir_step_id=step.step_id,
                )
            )
            report_steps.append(StepImplementation(ir_step_id=step.step_id, status="incomplete"))
            continue
        missing_inputs = _unresolved_runtime_inputs(step, binding, names)
        if missing_inputs:
            diagnostics.append(
                BuildDiagnostic(
                    severity="error",
                    code="RUNTIME_INPUT_UNRESOLVED",
                    message="Required runtime input has no inactive review representation",
                    ir_step_id=step.step_id,
                )
            )
            report_steps.append(
                StepImplementation(
                    ir_step_id=step.step_id,
                    status="incomplete",
                    missing_configuration=missing_inputs,
                )
            )
            continue
        parameters = {}
        configuration = {field.field_path: field.value for field in step.config}
        runtime_sources[step.step_id] = [
            mapping.source_step_id
            for mapping in step.input_mapping
            if not mapping.unresolved
            and mapping.source_step_id is not None
            and mapping.target_input
            in {input_.name for input_ in getattr(binding, "runtime_inputs", [])}
        ]
        unresolved = []
        for parameter in getattr(binding, "parameter_bindings", []):
            if parameter.source_kind == "constant":
                value = parameter.constant
            elif parameter.source_kind == "config":
                value = configuration.get(parameter.source_field)
            elif parameter.source_kind == "connection_slot":
                value = ""
                if step.connection_ref is not None:
                    slots.append(
                        ConnectionSlot(slot=step.connection_ref, connection_ref=step.connection_ref)
                    )
            else:
                continue
            if value is None and not parameter.unresolved_allowed:
                unresolved.append(parameter.source_field or parameter.parameter_path)
                continue
            set_parameter_path(parameters, parameter.parameter_path, value)
        try:
            parameter_errors = validate_parameters(
                definition.version_properties.get(str(min(versions)), definition.properties),
                parameters,
                min(versions),
            )
        except (KeyError, TypeError, ValueError):
            parameter_errors = ["Parameter schema cannot be validated locally"]
        if parameter_errors:
            unresolved.append("parameter schema")
        if unresolved:
            diagnostics.append(
                BuildDiagnostic(
                    severity="error",
                    code="MCP_PARAMETER_UNRESOLVED",
                    message="Catalog parameter value is unresolved",
                    ir_step_id=step.step_id,
                )
            )
            report_steps.append(
                StepImplementation(
                    ir_step_id=step.step_id,
                    status="incomplete",
                    missing_configuration=unresolved,
                )
            )
            continue
        name = _default_node_name(step)
        names[step.step_id] = name
        nodes.append(
            {
                "id": step.step_id,
                "name": name,
                "type": binding.node_type if binding is not None else "",
                "typeVersion": min(versions),
                "position": [(step.sequence - 1) * 240, 0],
                "parameters": parameters,
            }
        )
        report_steps.append(
            StepImplementation(
                ir_step_id=step.step_id, status="implemented", node_ids=[step.step_id]
            )
        )
    connections = {}
    for step in ir.steps:
        if step.step_id not in names:
            continue
        source_step_ids = [dependency.step_id for dependency in step.depends_on]
        source_step_ids.extend(runtime_sources.get(step.step_id, []))
        for source_step_id in dict.fromkeys(source_step_ids):
            source = names.get(source_step_id)
            if source is not None:
                connections.setdefault(source, {"main": [[]]})["main"][0].append(
                    {
                        "node": names[step.step_id],
                        "type": "main",
                        "index": 0,
                    }
                )
    report = _report(report_steps)
    return CompiledReviewWorkflow(
        workflow=N8nWorkflowCandidate(
            name=ir.goal,
            nodes=nodes,
            active=False,
            pinData={},
            settings={"executionOrder": "v1"},
            nodeGroups=[],
            connections=connections,
        ),
        connection_slots=list({slot.slot: slot for slot in slots}.values()),
        report=report,
        diagnostics=diagnostics,
    )


def set_parameter_path(parameters: dict[str, Any], path: str, value: Any) -> None:
    current = parameters
    *parents, leaf = path.split(".")
    for parent in parents:
        current = current.setdefault(parent, {})
    current[leaf] = value


def _ensure_node_ids(workflow: N8nWorkflowCandidate) -> N8nWorkflowCandidate:
    nodes = []
    for index, node in enumerate(workflow.nodes, start=1):
        if isinstance(node.get("id"), str) and node["id"]:
            nodes.append(node)
            continue
        name = node.get("name")
        nodes.append({**node, "id": name if isinstance(name, str) and name else f"node_{index}"})
    return workflow.model_copy(update={"nodes": nodes})


def _unresolved_runtime_inputs(step, binding, compiled_steps) -> list[str]:
    required = {input_.name for input_ in getattr(binding, "runtime_inputs", [])}
    mappings = {mapping.target_input: mapping for mapping in step.input_mapping}
    allowed = {
        parameter.source_field
        for parameter in getattr(binding, "parameter_bindings", [])
        if parameter.source_kind == "runtime_input" and parameter.unresolved_allowed
    }
    return sorted(
        name
        for name in required
        if (
            name not in mappings
            or mappings[name].unresolved
            and name not in allowed
            or not mappings[name].unresolved
            and mappings[name].source_step_id not in compiled_steps
        )
    )


def _default_node_name(step) -> str:
    return f"{step.sequence}. {step.name}"


def _report(steps: list[StepImplementation]) -> ImplementationReport:
    counts = {
        status: sum(step.status == status for step in steps)
        for status in ("implemented", "incomplete", "unsupported")
    }
    return ImplementationReport(
        total_ir_steps=len(steps),
        implemented_steps=counts["implemented"],
        incomplete_steps=counts["incomplete"],
        unsupported_steps=counts["unsupported"],
        steps=steps,
    )


def _presentation(ir: ConfirmedWorkflowIR) -> BuildPresentation:
    return BuildPresentation(
        workflowName=ir.goal,
        nodes=[
            {
                "irStepId": step.step_id,
                "name": _default_node_name(step),
                "position": [(step.sequence - 1) * 240, 0],
            }
            for step in ir.steps
        ],
    )


def _validated_presentation(
    presentation: BuildPresentation, ir: ConfirmedWorkflowIR
) -> BuildPresentation:
    step_ids = {step.step_id for step in ir.steps}
    presentation_ids = [node.ir_step_id for node in presentation.nodes]
    if set(presentation_ids) != step_ids or len(presentation_ids) != len(set(presentation_ids)):
        raise ValueError("presentation must cover each IR step")
    if len({node.name for node in presentation.nodes}) != len(presentation.nodes):
        raise ValueError("presentation node names must be unique")
    return presentation


def _apply_presentation(
    compiled: CompiledReviewWorkflow, presentation: BuildPresentation
) -> CompiledReviewWorkflow:
    nodes = {node.ir_step_id: node for node in presentation.nodes}
    replacements = {node["name"]: nodes[node["id"]] for node in compiled.workflow.nodes}
    workflow_nodes = [
        {
            **node,
            "name": replacements[node["name"]].name,
            "position": replacements[node["name"]].position,
        }
        for node in compiled.workflow.nodes
    ]
    connections = {}
    for source, groups in compiled.workflow.connections.items():
        connections[replacements[source].name] = {
            kind: [
                [{**edge, "node": replacements[edge["node"]].name} for edge in edges]
                for edges in outputs
            ]
            for kind, outputs in groups.items()
        }
    return CompiledReviewWorkflow(
        workflow=compiled.workflow.model_copy(
            update={
                "name": presentation.workflow_name,
                "nodes": workflow_nodes,
                "connections": connections,
            }
        ),
        connection_slots=compiled.connection_slots,
        report=compiled.report,
        diagnostics=compiled.diagnostics,
    )


def _validate_candidate(
    candidate: BuildCandidate,
    profile: TargetRuntimeProfile,
    mcp: ReadOnlyN8nMcpPort,
) -> list[BuildDiagnostic]:
    diagnostics = [*candidate.diagnostics]
    for node in candidate.workflow.nodes:
        try:
            result = mcp.validate_node(json.dumps(node, sort_keys=True))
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
        workflow_validation = mcp.validate_workflow(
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
                message=_mcp_message(
                    workflow_validation.errors, "MCP rejected the workflow"
                ),
            ))
    diagnostics.extend(check_workflow(
        candidate.workflow.model_dump(mode="json", by_alias=True, exclude_none=False),
        profile,
    ))
    return diagnostics


def _incomplete_report(ir: ConfirmedWorkflowIR) -> ImplementationReport:
    steps = [StepImplementation(ir_step_id=step.step_id, status="incomplete") for step in ir.steps]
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


def _mcp_message(errors: list[str], fallback: str) -> str:
    safe_prefixes = ("Unknown parameter: ", "Required parameter: ", "Invalid value: ")
    messages = [error for error in errors if error.startswith(safe_prefixes)]
    return "; ".join(messages[:10]) or fallback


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
        prohibited_policy_hash=_canonical_hash(
            {
                "prohibitedNodeTypes": profile.prohibited_node_types,
                "prohibitedOperations": [
                    rule.model_dump(mode="json", by_alias=True)
                    for rule in profile.prohibited_operations
                ],
            }
        ),
    )


class _McpBuildError(Exception):
    def __init__(self, code: str, message: str):
        self.diagnostic = BuildDiagnostic(severity="error", code=code, message=message)


def _node_definitions(
    ir: ConfirmedWorkflowIR,
    mcp: ReadOnlyN8nMcpPort,
    profile: TargetRuntimeProfile,
    capability_catalog: CapabilityCatalogSnapshot | None,
) -> tuple[
    list[dict[str, Any]],
    dict[tuple[str, str], tuple[Any, Any, list[int | float]]],
]:
    definitions = {}
    resolved_bindings = {}
    if profile.artifact_mode == "review":
        for node_type, versions in profile.known_node_versions.items():
            try:
                definition = mcp.get_node_definition(node_type)
            except Exception as error:
                raise _McpBuildError("MCP_DISCOVERY_FAILED", "MCP node discovery failed") from error
            allowed_versions = sorted(set(definition.versions) & set(versions))
            if not allowed_versions:
                raise _McpBuildError("MCP_NODE_UNRESOLVED", "No permitted MCP node version")
            definitions[node_type] = definition.model_copy(update={"versions": allowed_versions})
        return [
            definition.model_dump(mode="json", by_alias=True)
            for _, definition in sorted(definitions.items())
        ], resolved_bindings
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
        if profile.artifact_mode != "review":
            definition = definitions[matches[0].node_type]
            resolved_bindings[step.capability, step.capability_version] = (
                definition.model_copy(update={"node_type": definition.node_type}),
                definition,
                definition.versions,
            )
    return [
        definition.model_dump(mode="json", by_alias=True)
        for _, definition in sorted(definitions.items())
    ], resolved_bindings


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _canonical_hash(value: Mapping[str, Any]) -> str:
    return _sha256(json.dumps(value, sort_keys=True, separators=(",", ":")))
