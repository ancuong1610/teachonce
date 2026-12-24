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
from .field_references import (
    find_expressions,
    is_expression_string,
    is_field_name,
    render_compiler_field_expression,
    AMOUNT_FIELD,
    render_field_reference,
)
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
    "and parameters. Every workflow must also include active=false, pinData={}, "
    'settings={"executionOrder": "v1"}, nodeGroups=[], and connections. '
    "Preserve these fields on every repair. Use static "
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
            _reject_model_expressions(
                generated.workflow.model_dump(mode="json", by_alias=True, exclude_none=False)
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
                _reject_model_expressions(
                    repaired.workflow.model_dump(mode="json", by_alias=True, exclude_none=False)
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


_PROCESSED_LABEL = "teachonce-processed"
_PROCESSED_LABEL_FILTER = f" -label:{_PROCESSED_LABEL}"


def _reject_model_expressions(value: Any) -> None:
    if find_expressions(value):
        raise ValueError("Model output must not contain expressions")


def _validate_gmail_query(query: str) -> None:
    in_quote = False
    escaped = False
    depth = 0
    for ch in query:
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = False
            continue
        if ch == '"':
            in_quote = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("Gmail query has unbalanced parentheses")
    if in_quote:
        raise ValueError("Gmail query has unbalanced quotes")
    if depth != 0:
        raise ValueError("Gmail query has unbalanced parentheses")


def _format_gmail_query(raw: str) -> str:
    stripped = raw.strip()
    _validate_gmail_query(stripped)
    if not stripped:
        return f"-label:{_PROCESSED_LABEL}"
    return f"({stripped}){_PROCESSED_LABEL_FILTER}"


def _property_type(definition: Any, version: int | float, parameter_path: str) -> str | None:
    properties = definition.version_properties.get(str(version), definition.properties)
    root = parameter_path.split(".", 1)[0]
    for prop in properties:
        if isinstance(prop, Mapping) and prop.get("name") == root:
            kind = prop.get("type")
            return kind if isinstance(kind, str) else None
    return None


def _compute_branch_layout(
    steps: list[Any],
    compiled_ids: set[str],
    runtime_sources: Mapping[str, list[str]],
) -> tuple[
    dict[str, int],
    dict[str, dict[str, int]],
    dict[str, dict[str, set[str]]],
    list[tuple[str, str]],
]:
    """Order sibling branches by dependencies and compute node y-positions.

    Returns (y_positions, branch_ranks, branch_membership, errors).
    - y_positions: step_id -> y coordinate
    - branch_ranks: source_step_id -> {sibling_root_id: rank}
    - branch_membership: source_step_id -> {step_id: {sibling_root_ids containing step_id}}
    - errors: list of (step_id, reason) for cycles / unsatisfiable sibling orders
    """
    step_order = {step.step_id: index for index, step in enumerate(steps)}
    step_by_id = {step.step_id: step for step in steps}

    # Build forward adjacency for runtime_sources edges among compiled steps.
    children: dict[str, list[str]] = {sid: [] for sid in compiled_ids}
    primary_source: dict[str, str | None] = {}
    siblings_by_source: dict[str, list[str]] = {}
    for step in steps:
        sid = step.step_id
        if sid not in compiled_ids:
            continue
        sources = [s for s in runtime_sources.get(sid, []) if s in compiled_ids]
        for s in sources:
            children[s].append(sid)
        primary = sources[0] if sources else None
        primary_source[sid] = primary
        if primary is not None:
            siblings_by_source.setdefault(primary, []).append(sid)

    def _reachable_from(root: str) -> set[str]:
        visited = {root}
        stack = [root]
        while stack:
            current = stack.pop()
            for child in children.get(current, []):
                if child not in visited:
                    visited.add(child)
                    stack.append(child)
        return visited

    branch_ranks: dict[str, dict[str, int]] = {}
    branch_membership: dict[str, dict[str, set[str]]] = {}
    errors: list[tuple[str, str]] = []
    ordered_siblings: dict[str, list[str]] = {}

    for src, siblings in siblings_by_source.items():
        if len(siblings) <= 1:
            ordered_siblings[src] = list(siblings)
            continue

        # Map each step in a branch back to the sibling root(s) that reach it.
        membership: dict[str, set[str]] = {}
        members_by_root: dict[str, set[str]] = {}
        for root in siblings:
            reachable = _reachable_from(root)
            members_by_root[root] = reachable
            for member in reachable:
                membership.setdefault(member, set()).add(root)
        branch_membership[src] = membership

        # Precedence edges: if any step in branch B depends on any step in branch A, A < B.
        before: dict[str, set[str]] = {root: set() for root in siblings}
        indegree: dict[str, int] = {root: 0 for root in siblings}
        for root_b in siblings:
            for member in members_by_root[root_b]:
                for dep in step_by_id[member].depends_on:
                    for root_a in membership.get(dep.step_id, ()):
                        if root_a != root_b and root_b not in before[root_a]:
                            before[root_a].add(root_b)
                            indegree[root_b] += 1

        # Kahn's topological sort, tie-breaking by IR step list order.
        ready = sorted(
            [root for root in siblings if indegree[root] == 0],
            key=lambda sid: step_order[sid],
        )
        ordered: list[str] = []
        while ready:
            current = ready.pop(0)
            ordered.append(current)
            for nxt in sorted(before[current], key=lambda sid: step_order[sid]):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    ready.append(nxt)
            ready.sort(key=lambda sid: step_order[sid])

        if len(ordered) != len(siblings):
            unresolved = [root for root in siblings if root not in ordered]
            for root in unresolved:
                errors.append((
                    root,
                    "Sibling branch dependencies form a cycle or cannot be ordered",
                ))
            ordered_siblings[src] = list(siblings)
            continue

        ordered_siblings[src] = ordered
        branch_ranks[src] = {root: idx for idx, root in enumerate(ordered)}

    # Compute y positions in topological order of primary_source.
    y_positions: dict[str, int] = {}

    def _y_of(sid: str, visiting: set[str]) -> int:
        if sid in y_positions:
            return y_positions[sid]
        if sid in visiting:
            return 0
        visiting.add(sid)
        src = primary_source.get(sid)
        if src is None:
            y_positions[sid] = 0
        else:
            parent_y = _y_of(src, visiting)
            ranks = branch_ranks.get(src)
            branch_index = ranks[sid] if ranks and sid in ranks else 0
            y_positions[sid] = parent_y + branch_index * 240
        visiting.discard(sid)
        return y_positions[sid]

    for step in steps:
        if step.step_id in compiled_ids:
            _y_of(step.step_id, set())

    return y_positions, branch_ranks, branch_membership, errors


def _is_in_earlier_sibling_branch(
    dep_id: str,
    step_id: str,
    branch_ranks: Mapping[str, Mapping[str, int]],
    branch_membership: Mapping[str, Mapping[str, set[str]]],
) -> bool:
    for src, ranks in branch_ranks.items():
        membership = branch_membership.get(src, {})
        step_roots = membership.get(step_id, set())
        dep_roots = membership.get(dep_id, set())
        for step_root in step_roots:
            for dep_root in dep_roots:
                if (
                    dep_root != step_root
                    and dep_root in ranks
                    and step_root in ranks
                    and ranks[dep_root] < ranks[step_root]
                ):
                    return True
    return False


def compile_review_workflow(
    ir: ConfirmedWorkflowIR,
    resolved_bindings: Mapping[tuple[str, str], tuple[Any, Any, list[int | float]]],
) -> CompiledReviewWorkflow:
    nodes = []
    slots = []
    diagnostics = []
    report_steps = []
    names = {}
    positions = {}
    runtime_sources = {}
    compiled_output_fields: dict[str, set[str]] = {}
    # The amount is read from the body, which Gmail returns only for the full message.
    wants_amount = any(
        isinstance(field.value, Mapping) and AMOUNT_FIELD in field.value
        for other in ir.steps
        for field in other.config
        if field.field_path == "columnMapping"
    )
    compiled_steps_by_id: dict[str, tuple[Any, Any, int | float, dict[str, Any]]] = {}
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
        if find_expressions(configuration):
            diagnostics.append(
                BuildDiagnostic(
                    severity="error",
                    code="MCP_PARAMETER_UNRESOLVED",
                    message="Expressions are not allowed in step configuration",
                    ir_step_id=step.step_id,
                )
            )
            report_steps.append(
                StepImplementation(
                    ir_step_id=step.step_id,
                    status="incomplete",
                    missing_configuration=["expressions"],
                )
            )
            continue
        step_runtime_sources = [
            mapping.source_step_id
            for mapping in step.input_mapping
            if not mapping.unresolved
            and mapping.source_step_id is not None
            and mapping.target_input
            in {input_.name for input_ in getattr(binding, "runtime_inputs", [])}
        ]
        runtime_sources[step.step_id] = step_runtime_sources
        upstream_output_fields = {
            field
            for source_step_id in step_runtime_sources
            for field in compiled_output_fields.get(source_step_id, set())
        }
        unresolved = []
        error_message = "Catalog parameter value is unresolved"
        target_version = min(versions)
        for parameter in getattr(binding, "parameter_bindings", []):
            if parameter.source_kind == "constant":
                value = parameter.constant
            elif parameter.source_kind == "config":
                value = configuration.get(parameter.source_field)
                if (
                    step.capability == "gmail.search_messages"
                    and parameter.parameter_path == "filters.q"
                    and isinstance(value, str)
                ):
                    try:
                        value = _format_gmail_query(value)
                    except ValueError as error:
                        unresolved.append(parameter.source_field or parameter.parameter_path)
                        error_message = str(error)
                        continue
            elif parameter.source_kind == "field_reference":
                if (
                    not parameter.source_field
                    or not is_field_name(parameter.source_field)
                    or parameter.source_field not in upstream_output_fields
                ):
                    unresolved.append(parameter.source_field or parameter.parameter_path)
                    continue
                value = render_field_reference(parameter.source_field)
            elif parameter.source_kind == "connection_slot":
                kind = _property_type(definition, target_version, parameter.parameter_path)
                value = [] if kind == "multiOptions" else ""
                if step.connection_ref is not None:
                    slots.append(
                        ConnectionSlot(slot=step.connection_ref, connection_ref=step.connection_ref)
                    )
                if (
                    step.capability == "gmail.mark_processed"
                    and parameter.parameter_path == "labelIds"
                    and value == []
                ):
                    if step.connection_ref is not None:
                        slots.append(
                            ConnectionSlot(
                                slot=f"labelIds:{_PROCESSED_LABEL}",
                                connection_ref=step.connection_ref,
                            )
                        )
                    diagnostics.append(
                        BuildDiagnostic(
                            severity="warning",
                            code="CONNECTION_SLOT_UNRESOLVED",
                            message=(
                                f"Unresolved labelIds slot: select Gmail label "
                                f"{_PROCESSED_LABEL} before running"
                            ),
                            ir_step_id=step.step_id,
                            path=f"/{step.step_id}/parameters/labelIds",
                        )
                    )
            else:
                continue
            if value is None and not parameter.unresolved_allowed:
                unresolved.append(parameter.source_field or parameter.parameter_path)
                continue
            set_parameter_path(parameters, parameter.parameter_path, value)
        if wants_amount and step.capability == "gmail.search_messages":
            parameters["simple"] = False
        if binding.node_type == "n8n-nodes-base.set" and "columnMapping" in configuration:
            column_mapping = configuration["columnMapping"]
            if not isinstance(column_mapping, Mapping) or not column_mapping:
                unresolved.append("columnMapping")
            else:
                assignments = []
                for source_field, column_name in column_mapping.items():
                    if (
                        not is_field_name(source_field)
                        or (
                            source_field not in upstream_output_fields
                            and source_field != AMOUNT_FIELD
                        )
                    ):
                        unresolved.append(str(source_field))
                        continue
                    if (
                        not isinstance(column_name, str)
                        or not column_name.strip()
                        or is_expression_string(column_name)
                    ):
                        unresolved.append(str(source_field))
                        continue
                    assignments.append(
                        {
                            "name": column_name,
                            "value": render_compiler_field_expression(
                                source_field, full_message=wants_amount
                            ),
                            "type": "string",
                        }
                    )
                parameters["mode"] = "manual"
                parameters["includeOtherFields"] = False
                parameters["assignments"] = {"assignments": assignments}
        if find_expressions(
            parameters,
            allow_field_references=True,
            allow_compiler_expressions=binding.node_type == "n8n-nodes-base.set",
        ):
            unresolved.append("expressions")
            error_message = "Unexpected expression in compiled parameters"
        try:
            parameter_errors = validate_parameters(
                definition.version_properties.get(str(target_version), definition.properties),
                parameters,
                target_version,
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
                    message=error_message,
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
        compiled_output_fields[step.step_id] = set(getattr(binding, "output_fields", []))
        compiled_steps_by_id[step.step_id] = (step, binding, target_version, parameters)

    y_positions, branch_ranks, branch_membership, branch_errors = _compute_branch_layout(
        list(ir.steps), set(compiled_steps_by_id), runtime_sources
    )
    cycle_step_ids = {sid for sid, _ in branch_errors}
    for sid, reason in branch_errors:
        diagnostics.append(
            BuildDiagnostic(
                severity="error",
                code="BRANCH_ORDER_CYCLE",
                message=reason,
                ir_step_id=sid,
            )
        )
        names.pop(sid, None)
        compiled_steps_by_id.pop(sid, None)

    for step in ir.steps:
        if step.step_id in cycle_step_ids:
            report_steps.append(
                StepImplementation(
                    ir_step_id=step.step_id,
                    status="incomplete",
                    missing_configuration=["branch order"],
                )
            )
            continue
        entry = compiled_steps_by_id.get(step.step_id)
        if entry is None:
            continue
        _, binding, target_version, parameters = entry
        name = names[step.step_id]
        position = [(step.sequence - 1) * 240, y_positions.get(step.step_id, 0)]
        positions[name] = position
        node: dict[str, Any] = {
            "id": step.step_id,
            "name": name,
            "type": binding.node_type if binding is not None else "",
            "typeVersion": target_version,
            "position": position,
            "parameters": parameters,
        }
        if getattr(binding, "execute_once", False):
            node["executeOnce"] = True
        nodes.append(node)
        report_steps.append(
            StepImplementation(
                ir_step_id=step.step_id, status="implemented", node_ids=[step.step_id]
            )
        )

    connections: dict[str, Any] = {}
    for step in ir.steps:
        if step.step_id not in names:
            continue
        source_step_ids = [
            dependency.step_id
            for dependency in step.depends_on
            if not _is_in_earlier_sibling_branch(
                dependency.step_id, step.step_id, branch_ranks, branch_membership
            )
        ]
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
    for groups in connections.values():
        groups["main"][0].sort(
            key=lambda edge: (positions[edge["node"]][1], positions[edge["node"]][0])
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
