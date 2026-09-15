# TeachOnce

TeachOnce giúp người không chuyên kỹ thuật biến một quy trình lặp lại thành workflow n8n: người dùng chỉ cần thể hiện công việc một lần, hệ thống diễn giải thành các bước nghiệp vụ, tạo workflow để review và chỉ cho phép chạy thật sau các lớp kiểm soát của Backend.

Ví dụ hiện có: nhận email Gmail có file CSV, lấy file đính kèm, tách các dòng CSV và chuẩn bị append vào Google Sheets.

## Trạng thái hiện tại

Phần AI hiện tạo được **workflow review-only, inactive, không có credentials**. Workflow được kiểm tra bằng catalog capability, schema n8n từ MCP local và checker xác định trước khi import vào n8n.

Đã có:

- Contract có version cho dữ liệu Backend, workflow draft, confirmation, IR và build result.
- Plan Agent chuyển Interaction Packet thành workflow draft theo ngôn ngữ nghiệp vụ.
- Xác nhận gắn với đúng draft ID, revision, content hash, catalog và policy.
- Build Agent tạo graph/parameter từ binding trong catalog, không cho model tự đoán node type, version hoặc parameter path ở review mode.
- Local MCP đọc metadata n8n `2.38.7` và kiểm tra node/workflow.
- Gmail CSV -> Google Sheets review workflow gồm bốn node: Gmail Trigger -> Gmail attachment -> Extract From File -> Google Sheets.
- Import local chỉ với `active: false`, không credentials, không resource ID và không execution.

Chưa có production E2E: lưu/publish draft ở Backend, bind credentials, preview dữ liệu thật, approval cho từng lần ghi, execution, activation, logs, rollback, recorder và UI review.

## Luồng chính

```text
Recorder / Backend
  -> Interaction Packet (đã redaction, không secrets)
  -> Plan Agent
  -> Workflow Draft + review issues
  -> User/Backend confirmation đúng revision
  -> Confirmed Workflow IR
  -> Build Agent + capability catalog + n8n MCP
  -> inactive n8n review artifact
  -> Backend tương lai: bind credential, preview, approval, execute, activate
```

AI không nhận password, token, credential ID hoặc resource ID. RAG/examples có thể giúp model hiểu use case, nhưng catalog và MCP mới là nguồn quyết định node, version, parameter và graph hợp lệ.

## Plan Agent

Plan Agent hiểu hành vi người dùng ở mức nghiệp vụ, không tự viết n8n JSON.

Nhiệm vụ:

1. Nhận Interaction Packet đã được Backend kiểm tra.
2. Chọn capability/version được phép từ catalog.
3. Tạo business phases, semantic steps, config, dependencies và runtime input/output mapping.
4. Gắn provenance cho mọi thông tin: observed, inferred, policy hoặc user edit.
5. Trả `confirmable`, `draft_valid` hoặc `needs_review` khi còn vấn đề cần người dùng chấp nhận.
6. Finalize draft chỉ khi confirmation khớp chính xác với revision/hash/policy/catalog.

Các file chính:

| File | Vai trò |
|---|---|
| `ai/src/teachonce_ai/backend_packet.py` | Chuyển packet Backend sang contract chuẩn. |
| `ai/src/teachonce_ai/contracts/interaction_packet.py` | Contract input, privacy và evidence. |
| `ai/src/teachonce_ai/plan.py` | `PlanService`, review validation và `finalize_workflow()`. |
| `ai/src/teachonce_ai/contracts/workflow_draft.py` | Draft, readiness issue, confirmation và hash. |
| `ai/src/teachonce_ai/contracts/workflow_ir_v2.py` | Confirmed IR bất biến cho Build. |
| `ai/src/teachonce_ai/ports.py` | Catalog, retrieval và model interfaces. |

`TECHNICAL_CAPABILITY_REVIEW` là ví dụ của review issue: CSV extraction có thể là dependency kỹ thuật được suy ra, nên auto-confirm không được bỏ qua nó. Confirmation phải có `acceptedIssueCodes` đúng issue code và đúng draft revision.

## Build Agent

Build Agent biến Confirmed IR thành artifact n8n review-only.

Nhiệm vụ:

1. Đọc binding của capability từ catalog: node type, allowed version, static parameters, connection slots, runtime inputs/outputs.
2. Dùng MCP local để xác nhận node/parameter tồn tại trong n8n đang chạy.
3. Compile parameter và graph theo catalog, thay vì tin parameter/edge do model tạo.
4. Kiểm tra node, workflow, secrets, credentials, expressions, runtime resource IDs và policy cấm node nguy hiểm.
5. Chỉ import artifact inactive khi tất cả validation pass.

Các file chính:

| File | Vai trò |
|---|---|
| `ai/src/teachonce_ai/build.py` | `BuildService` và deterministic review compiler. |
| `ai/src/teachonce_ai/review_profile.py` | Capability -> n8n node/version trong review profile. |
| `ai/src/teachonce_ai/adapters/local_n8n_catalog.py` | Export node metadata từ Docker n8n. |
| `ai/src/teachonce_ai/adapters/local_n8n_mcp.py` | MCP client local read-only. |
| `ai/src/teachonce_ai/adapters/n8n_parameter_validation.py` | Validator tĩnh cho descriptor n8n. |
| `ai/src/teachonce_ai/minimal_checker.py` | Kiểm tra policy/security cuối cùng. |
| `ai/src/teachonce_ai/runtime.py` | Docker CLI import inactive. |
| `ai/src/teachonce_ai/local_pipeline.py` | CLI Plan -> confirmation -> Build -> import. |

## Capability catalog và provider mới

Gmail không phải input duy nhất. Để hỗ trợ Slack, webhook, form, Drive, schedule hoặc database, thêm dữ liệu catalog và test fixture, không thêm nhánh `if provider == ...` vào Plan/Build.

Mỗi capability cần ít nhất:

- `capabilityId`, version, risk và application hosts được phép.
- Runtime binding: n8n node type và allowed versions.
- `parameterBindings` cho constant/config/connection slot.
- `runtimeInputs` và `runtimeOutputs` cho luồng dữ liệu giữa các bước.
- Packet/catalog fixture và E2E test.

Nếu capability không có trong catalog, Plan bị reject. Nếu n8n MCP không có node/version tương ứng, Build trả `BUILD_FAILED` và không import.

Catalog/fixture quan trọng:

| File | Vai trò |
|---|---|
| `ai/fixtures/backend/gmail-to-sheets-review-catalog.json` | Binding Gmail, CSV extraction và Google Sheets. |
| `ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json` | Packet mẫu Gmail CSV -> Sheets. |
| `ai/fixtures/backend/catalog-only-review-catalog.json` | Chứng minh thêm capability bằng catalog data. |
| `ai/capability-catalog/mvp-capabilities.json` | Catalog legacy/golden contract. |

## Các plan đã hoàn thành

Các checkbox trong plan cũ có thể chưa được cập nhật; trạng thái thực tế được chứng minh bởi code, commits và tests.

| Milestone | Kết quả |
|---|---|
| AI contract foundation | Versioned packet/process/IR/artifact contracts, schema export, secret/provenance/graph validation. |
| Plan/Build importable draft | Workflow Draft v2, revision-bound confirmation, Confirmed IR và BuildResult. |
| Local build runtime | OpenRouter adapter, checker, Docker import inactive n8n `2.38.7`. |
| Local MCP build agent | Read-only catalog discovery, static node/workflow validation và review profile. |
| Dynamic runtime bindings | Catalog-driven parameter/graph compilation, structured runtime mappings, catalog-only extensibility proof. |
| Gmail CSV review workflow | Bốn bước Gmail -> attachment -> CSV rows -> Sheets review artifact và explicit technical capability acceptance. |

Plan/spec chi tiết:

- `docs/superpowers/plans/2026-09-14-dynamic-plan-build-runtime-bindings.md`
- `docs/superpowers/plans/2026-09-14-constrained-mcp-build-agent.md`
- `docs/superpowers/specs/2026-09-14-dynamic-plan-build-runtime-bindings-design.md`
- `docs/superpowers/specs/2026-09-14-constrained-mcp-build-agent-design.md`

## Cài đặt

Yêu cầu:

- Python 3.12.
- [uv](https://docs.astral.sh/uv/).
- Docker, chỉ cần cho MCP/live inactive import.
- Container Docker tên `n8n`, image `n8nio/n8n:2.38.7` khi chạy local n8n integration.

Code Python nằm trong `ai/`; các lệnh dưới đây chạy từ repository root:

```bash
# Full offline test suite
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q

# Lint
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests

# Kiểm tra lockfile và whitespace
uv lock --check --directory ai
git diff --check
```

## Chạy các kiểm tra chính

```bash
# Gmail CSV -> Google Sheets fixture E2E, không gọi network, không import thật
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  pytest ai/tests/test_gmail_to_sheets_e2e.py -q

# Đọc schema thật từ n8n Docker và validate qua MCP
TEACHONCE_DOCKER_SMOKE=1 uv run --python 3.12 --no-project \
  --with-editable './ai[test]' pytest ai/tests/test_docker_mcp_smoke.py -q

# Regenerate schemas và đảm bảo schema được commit
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.contracts.schema_export
git diff --exit-code -- ai/schemas
```

## Chạy local pipeline

### Offline fixture

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --manual-review --model-fixture --output-dir local-pipeline-output
```

Lệnh trên ghi `workflow-draft.json` và dừng để review. `--auto-confirm` chỉ dùng cho draft `confirmable`; nó không bỏ qua `needs_review` hoặc blocking issue.

### Review Gmail CSV với model thật

Không đặt key trong source, fixture hoặc prompt. Đặt environment variables ở shell:

```bash
export OPENROUTER_API_KEY='...'
export TEACHONCE_PLAN_MODEL='openai/gpt-4.1-mini'

uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json \
  --manual-review --review-only --output-dir gmail-review-output
```

Để tiếp tục sau review, tạo confirmation JSON khớp với draft đã lưu. Với technical capability review, payload cần có:

```json
{
  "schemaVersion": "2.0.0",
  "confirmationId": "confirm_gmail_csv_review",
  "draftId": "<draft id>",
  "draftRevision": 1,
  "draftContentHash": "<draft hash>",
  "actorId": "<reviewer>",
  "confirmedAt": "2026-09-15T00:00:00Z",
  "catalogVersion": "<catalog version>",
  "policyVersion": "<policy version>",
  "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"]
}
```

Sau đó dùng `--manual-review --confirmation confirmation.json --review-only --import-inactive`. Import này vẫn không activate hoặc execute workflow.

## Roadmap đến E2E production

1. Backend bind `connectionRef` với credentials/resource thật sau confirmation.
2. Chạy sandbox preview: đọc Gmail/CSV, trả rows và duplicates, chưa ghi Sheets.
3. Backend phát approval token gắn với chính payload preview cho mỗi lần write.
4. Chạy Gmail -> Sheets sandbox, kiểm tra idempotency qua nhiều lần run.
5. Persist lifecycle, logs, pause/resume, rollback và activation.
6. Tích hợp recorder, Backend APIs và UI review cho người dùng cuối.

## Tài liệu khác

- `CONTRIBUTING.md`: quy tắc đóng góp và an toàn.
- `ai/README.md`: contract/runtime notes chi tiết cho AI developers.
- `ai/LOCAL_MCP.md`: local MCP và Docker n8n.
- `docs/product-requirements.md`: mục tiêu sản phẩm.
- `docs/mvp-backlog.md`: backlog sản phẩm.
- `docs/architecture.md`: kiến trúc đề xuất cấp sản phẩm; một số phần như recorder/UI/production runtime vẫn chưa được implement.
