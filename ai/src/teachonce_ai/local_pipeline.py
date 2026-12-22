import argparse
import json
import os
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from .adapters.local_n8n_mcp import LocalN8nMcpClient
from .adapters.openrouter import OpenRouterStructuredModel
from .backend_packet import adapt_backend_packet
from .build import BuildService
from .contracts.build_result import BuildContext, BuildDiagnostic, BuildResult
from .contracts.runtime_profile import TargetRuntimeProfile
from .contracts.workflow_draft import (
    WorkflowConfirmation,
    WorkflowDraft,
    WorkflowDraftContent,
    workflow_draft_hash,
)
from .contracts.workflow_ir_v2 import FinalizationResult
from .plan import PlanContextLimitError, PlanModelError, PlanService, finalize_workflow
from .ports import (
    CapabilityCatalogSnapshot,
    PlanningPolicySnapshot,
    ReadOnlyN8nMcpPort,
    RetrievalPort,
    RetrievedSource,
    StructuredModelPort,
)
from .review_profile import create_review_profile
from .runtime import (
    _IMPORT_PROFILE,
    LocalN8nCliRuntime,
    N8nImportRuntimePort,
    RuntimeImportResult,
)

_FIXTURES_DIR = Path(__file__).parents[2] / "fixtures/backend"
_BUILD_SKILL = "Use only local, credential-free, inactive n8n nodes."
_REVIEW_TASKS = {
    "gmail-to-sheets": (
        "gmail-to-sheets-review-catalog.json",
        "gmail-to-sheets-review-policy.json",
    ),
    "gmail-invoices-to-sheets": (
        "gmail-invoices-to-sheets-review-catalog.json",
        "gmail-invoices-to-sheets-review-policy.json",
    ),
    "gmail-to-excel": (
        "gmail-to-excel-review-catalog.json",
        "gmail-to-excel-review-policy.json",
    ),
}


class LocalPipelineConfigurationError(ValueError):
    pass

_FIXTURE_DRAFT_CONTENT = {
    "goal": "Represent the recorded YouTube visit.",
    "summary": "Start a manual workflow and complete without external effects.",
    "businessPhases": [{
        "businessPhaseId": "phase_local",
        "sequence": 1,
        "name": "Manual local workflow",
        "stepIds": ["step_trigger", "step_finish"],
        "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
    }],
    "steps": [
        {
            "stepId": "step_trigger",
            "sequence": 1,
            "name": "Start manually",
            "description": "Start the workflow manually.",
            "kind": "trigger",
            "capability": "n8n.manualTrigger",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
        },
        {
            "stepId": "step_finish",
            "sequence": 2,
            "name": "Complete safely",
            "description": "Complete without external effects.",
            "kind": "transform",
            "capability": "n8n.noOp",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_trigger"}],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action-001"]}],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "confirmable", "issues": []},
    "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
}

_FIXTURE_BUILD_CANDIDATE = {
    "schemaVersion": "2.0.0",
    "workflow": {
        "name": "Local inactive draft",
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
    },
    "connectionSlots": [],
    "report": {
        "totalIrSteps": 2,
        "implementedSteps": 2,
        "incompleteSteps": 0,
        "unsupportedSteps": 0,
        "steps": [
            {"irStepId": "step_trigger", "status": "implemented", "nodeIds": ["manual_1"]},
            {"irStepId": "step_finish", "status": "implemented", "nodeIds": ["noop_1"]},
        ],
    },
    "diagnostics": [],
}


class FixtureModel:
    model_id = "local-fixture-model"

    def generate(self, request, *, max_output_tokens):
        response = (
            WorkflowDraftContent.model_validate(_FIXTURE_DRAFT_CONTENT).model_dump(by_alias=True)
            if "packet" in request
            else _FIXTURE_BUILD_CANDIDATE
        )
        return json.loads(json.dumps(response))


class FixtureRetrieval:
    def __init__(self, sources: list[RetrievedSource]):
        self.sources = sources

    def search(self, query: str, *, corpus_version: str, limit: int) -> list[RetrievedSource]:
        matching_sources = [
            source for source in self.sources if source.corpus_version == corpus_version
        ]
        return matching_sources[:limit]


@dataclass(frozen=True)
class LocalPipelineDependencies:
    model: StructuredModelPort
    retrieval: RetrievalPort
    catalog: CapabilityCatalogSnapshot
    policy: PlanningPolicySnapshot
    profile: TargetRuntimeProfile
    runtime: N8nImportRuntimePort
    corpus_version: str
    mcp: ReadOnlyN8nMcpPort | None = None
    task: str = ""


@dataclass(frozen=True)
class LocalPipelineResult:
    stage: Literal["draft", "built", "build_failed", "imported", "runtime_failed"]
    draft_path: Path | None
    finalization: FinalizationResult | None
    build: BuildResult | None
    runtime_import: RuntimeImportResult | None


def load_local_dependencies(
    *, model_fixture: bool = False, review_only: bool = False, review_task: str = "gmail-to-sheets"
) -> LocalPipelineDependencies:
    if review_task not in _REVIEW_TASKS:
        raise LocalPipelineConfigurationError(f"Unknown review task: {review_task}")
    review_catalog, review_policy = _REVIEW_TASKS[review_task]
    catalog_name = review_catalog if review_only else "local-catalog.json"
    policy_name = review_policy if review_only else "local-policy.json"
    catalog = CapabilityCatalogSnapshot.model_validate(_load_json(catalog_name))
    policy = PlanningPolicySnapshot.model_validate(_load_json(policy_name))
    retrieval_payload = _load_json("local-retrieval.json")
    corpus_version = retrieval_payload["corpusVersion"]
    retrieval = FixtureRetrieval([
        RetrievedSource.model_validate(source) for source in retrieval_payload["sources"]
    ])
    if model_fixture:
        model: StructuredModelPort = FixtureModel()
    else:
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise LocalPipelineConfigurationError(
                "OPENROUTER_API_KEY is required without --model-fixture"
            )
        model_id = os.environ.get("TEACHONCE_PLAN_MODEL")
        if not model_id:
            raise LocalPipelineConfigurationError(
                "TEACHONCE_PLAN_MODEL is required without --model-fixture"
            )
        model = OpenRouterStructuredModel(model_id, api_key)
    return LocalPipelineDependencies(
        model=model,
        retrieval=retrieval,
        catalog=catalog,
        policy=policy,
        profile=_IMPORT_PROFILE,
        runtime=LocalN8nCliRuntime(),
        corpus_version=corpus_version,
        task=review_task if review_only else "",
    )


def _requires_write_confirmation(
    draft: WorkflowDraft,
    catalog: CapabilityCatalogSnapshot,
    policy: PlanningPolicySnapshot,
) -> bool:
    if not any(rule.policy_id == "policy_confirm_write_actions" for rule in policy.rules):
        return False
    risk_by_capability = {
        (capability.capability_id, capability.version): capability.risk
        for capability in catalog.capabilities
    }
    return any(
        step.kind == "write"
        or risk_by_capability.get((step.capability, step.capability_version)) == "write"
        for step in draft.steps
    )


def run_plan(
    packet,
    mode: Literal["manual", "auto-confirm"],
    *,
    dependencies: LocalPipelineDependencies,
) -> WorkflowDraft | FinalizationResult:
    draft = PlanService(model=dependencies.model, retrieval=dependencies.retrieval).plan(
        packet,
        draft_id="draft_local",
        approved_action_ids=[action.action_id for action in packet.actions],
        approved_evidence_refs=list(dict.fromkeys(
            reference for action in packet.actions for reference in action.evidence_refs
        )),
        catalog=dependencies.catalog,
        policy=dependencies.policy,
        corpus_version=dependencies.corpus_version,
    )
    if mode == "manual":
        return draft
    if mode != "auto-confirm":
        raise ValueError("mode must be manual or auto-confirm")
    if draft.readiness.status != "confirmable":
        return draft
    if _requires_write_confirmation(draft, dependencies.catalog, dependencies.policy):
        return draft
    confirmation = WorkflowConfirmation(
        schemaVersion="2.0.0",
        confirmationId="confirm_local",
        draftId=draft.draft_id,
        draftRevision=draft.revision,
        draftContentHash=workflow_draft_hash(draft),
        actorId="local-auto-confirm",
        confirmedAt=datetime.now(UTC),
        catalogVersion=draft.catalog_version,
        policyVersion=draft.policy_version,
    )
    return finalize_workflow(draft, confirmation)


def run_local_pipeline(
    packet_path: Path,
    *,
    mode: Literal["manual", "auto-confirm"],
    output_dir: Path,
    dependencies: LocalPipelineDependencies,
    import_inactive: bool = False,
    review_only: bool = False,
) -> LocalPipelineResult:
    with packet_path.open(encoding="utf-8") as source:
        packet = adapt_backend_packet(json.load(source))
    result = run_plan(packet, mode, dependencies=dependencies)
    if isinstance(result, WorkflowDraft):
        output_dir.mkdir(parents=True, exist_ok=True)
        draft_path = output_dir / "workflow-draft.json"
        with draft_path.open("w", encoding="utf-8") as destination:
            json.dump(result.model_dump(mode="json", by_alias=True), destination, indent=2)
        return LocalPipelineResult("draft", draft_path, None, None, None)

    return _build_finalization(
        result, dependencies=dependencies, import_inactive=import_inactive, review_only=review_only
    )


def _build_finalization(
    finalization: FinalizationResult,
    *,
    dependencies: LocalPipelineDependencies,
    import_inactive: bool,
    review_only: bool = False,
) -> LocalPipelineResult:
    with (nullcontext(dependencies.mcp) if dependencies.mcp is not None
          else LocalN8nMcpClient()) as mcp:
        profile = (
            create_review_profile(dependencies.catalog, mcp)
            if review_only
            else dependencies.profile
        )
        build = BuildService(dependencies.model, _BUILD_SKILL, mcp).build(
            finalization.ir,
            profile,
            BuildContext(corpusVersion=dependencies.corpus_version),
            build_id="build_local",
            capability_catalog=dependencies.catalog,
        )
    if not build.importable:
        return LocalPipelineResult("build_failed", None, finalization, build, None)
    if not import_inactive:
        return LocalPipelineResult("built", None, finalization, build, None)
    runtime_import = dependencies.runtime.import_inactive(build.workflow, profile)
    if runtime_import.imported and review_only:
        runtime_import.diagnostics.append(
            BuildDiagnostic(
                severity="warning", code="REVIEW_ONLY_ARTIFACT",
                message="Imported inactive review-only artifact",
            )
        )
    stage = "imported" if runtime_import.imported else "runtime_failed"
    return LocalPipelineResult(stage, None, finalization, build, runtime_import)


def _load_confirmation(path: Path) -> WorkflowConfirmation:
    with path.open(encoding="utf-8") as source:
        return WorkflowConfirmation.model_validate(json.load(source))


def _load_draft(path: Path) -> WorkflowDraft:
    with path.open(encoding="utf-8") as source:
        return WorkflowDraft.model_validate(json.load(source))


def _result_payload(result: LocalPipelineResult) -> dict[str, object]:
    diagnostics = []
    if result.build is not None:
        diagnostics.extend(
            diagnostic.model_dump(mode="json", by_alias=True)
            for diagnostic in result.build.diagnostics
        )
    if result.runtime_import is not None:
        diagnostics.extend(
            diagnostic.model_dump(mode="json", by_alias=True)
            for diagnostic in result.runtime_import.diagnostics
        )
    return {
        "stage": result.stage,
        "draftPath": str(result.draft_path) if result.draft_path else None,
        "diagnostics": diagnostics,
    }


def _write_result(output_dir: Path, result: LocalPipelineResult) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = _result_payload(result)
    with (output_dir / "result.json").open("w", encoding="utf-8") as destination:
        json.dump(payload, destination, indent=2)
    return payload


def _write_failure(
    output_dir: Path,
    code: str,
    message: str,
    plan_diagnostics: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "stage": "failed",
        "draftPath": None,
        "diagnostics": [{
            "severity": "error", "code": code, "message": message,
            **({"planDiagnostics": plan_diagnostics} if plan_diagnostics is not None else {}),
        }],
    }
    with (output_dir / "result.json").open("w", encoding="utf-8") as destination:
        json.dump(payload, destination, indent=2)
    return payload


def _plan_diagnostics(error: PlanModelError) -> list[dict[str, object]]:
    try:
        diagnostics = json.loads(str(error))
    except (TypeError, ValueError):
        return []
    if not isinstance(diagnostics, list):
        return []
    safe = []
    for diagnostic in diagnostics[:20]:
        if not isinstance(diagnostic, dict):
            continue
        location = diagnostic.get("location", [])
        kind = diagnostic.get("type")
        message = diagnostic.get("message")
        if (
            not isinstance(location, list)
            or not isinstance(kind, str)
            or not isinstance(message, str)
        ):
            continue
        safe.append({
            "location": [part if isinstance(part, int) else "<field>" for part in location[:8]],
            "type": kind[:64],
            "message": message[:200],
        })
    return safe


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create an inactive local n8n workflow draft.")
    parser.add_argument("--packet", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--manual-review", action="store_true")
    mode.add_argument("--auto-confirm", action="store_true")
    parser.add_argument("--confirmation", type=Path)
    parser.add_argument("--import-inactive", action="store_true")
    parser.add_argument("--review-only", action="store_true")
    parser.add_argument(
        "--review-task",
        choices=tuple(_REVIEW_TASKS),
        default="gmail-to-sheets",
    )
    parser.add_argument("--model-fixture", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--output-dir", type=Path, default=Path("local-pipeline-output"))
    return parser


def main(arguments: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(arguments)
    if args.confirmation and not args.manual_review:
        parser.error("--confirmation requires --manual-review")
    if args.import_inactive and args.manual_review and not args.confirmation:
        parser.error("--import-inactive requires confirmation or --auto-confirm")
    if args.review_only and not args.import_inactive and not args.manual_review:
        parser.error("--review-only requires --import-inactive")

    try:
        dependencies = load_local_dependencies(
            model_fixture=args.model_fixture,
            review_only=args.review_only,
            review_task=args.review_task,
        )
        if args.confirmation:
            draft = _load_draft(args.output_dir / "workflow-draft.json")
            result = _build_finalization(
                finalize_workflow(draft, _load_confirmation(args.confirmation)),
                dependencies=dependencies,
                import_inactive=args.import_inactive,
                review_only=args.review_only,
            )
        else:
            result = run_local_pipeline(
                args.packet,
                mode="manual" if args.manual_review else "auto-confirm",
                output_dir=args.output_dir,
                dependencies=dependencies,
                import_inactive=args.import_inactive,
                review_only=args.review_only,
            )
        payload = _write_result(args.output_dir, result)
    except PlanModelError as error:
        message = str(error)
        safe_message = (
            message
            if message.startswith("OpenRouter ")
            else "Plan model generation or validation failed"
        )
        print(json.dumps(_write_failure(
            args.output_dir,
            "PLAN_MODEL_FAILED",
            safe_message,
            _plan_diagnostics(error),
        )))
        return 1
    except PlanContextLimitError:
        print(json.dumps(_write_failure(
            args.output_dir, "PLAN_CONTEXT_LIMIT", "Plan request exceeded the local safety limit"
        )))
        return 1
    except RuntimeError:
        print(json.dumps(_write_failure(
            args.output_dir, "LOCAL_MCP_FAILED", "Local MCP discovery or validation failed"
        )))
        return 1
    except (OSError, ValueError, ExceptionGroup):
        print(json.dumps(_write_failure(
            args.output_dir,
            "PIPELINE_INPUT_FAILED",
            "Local pipeline input or configuration is invalid",
        )))
        return 1

    print(json.dumps(payload))
    return 0 if result.stage not in {"build_failed", "runtime_failed"} else 1


def _load_json(name: str):
    with (_FIXTURES_DIR / name).open(encoding="utf-8") as source:
        return json.load(source)


if __name__ == "__main__":
    raise SystemExit(main())
