# TeachOnce — Local RAG Pipeline

TeachOnce giúp người dùng mô tả một tác vụ bằng ngôn ngữ tự nhiên, sau đó Agent tìm workflow n8n tương tự để tham khảo khi thiết kế workflow mới.

Phạm vi hiện tại là một RAG pipeline local, có thể test bằng Swagger:

```text
n8n JSON → metadata + embedding local → Qdrant Docker → POST /rag/search → Agent
```

## Kết quả hiện tại

- Qdrant chạy local bằng Docker.
- Embedding miễn phí, local: `intfloat/multilingual-e5-small`.
- Dataset nằm trong Git submodule `vendor/n8n-workflows`.
- Khoảng 2,075 workflow JSON; lần ingest đã index `2,061` workflow.
- Search hỗ trợ câu hỏi tiếng Việt.
- Swagger UI: `http://localhost:8000/docs`.
- JSON nguồn được giữ nguyên, không sửa hoặc ghi đè.

## Công nghệ và cấu trúc

| Thành phần | Công nghệ |
|---|---|
| Vector database | Qdrant Docker |
| Embedding | `intfloat/multilingual-e5-small` |
| API | FastAPI + Uvicorn |
| Dataset | `Zie619/n8n-workflows` |
| Test | pytest |

```text
teachonce/
├── docker-compose.rag.yml
├── requirements.txt
├── rag/
│   ├── service.py              # metadata, embedding, Qdrant search
│   └── api.py                  # POST /rag/search
├── scripts/ingest_workflows.py # nạp workflow vào Qdrant
├── tests/                      # service + API tests
└── vendor/n8n-workflows/       # dữ liệu JSON gốc
```

## Cài đặt từ đầu

```powershell
git clone -b codex/design-rag --recurse-submodules `
  https://gitlab.com/Nauq2001/teachonce.git
cd teachonce
git submodule update --init --recursive

py -m venv .rag-venv
.\.rag-venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Lần chạy đầu sẽ tải model về cache local; các lần sau dùng lại cache.

## Chạy Qdrant và ingest

```powershell
docker compose -f docker-compose.rag.yml up -d
docker compose -f docker-compose.rag.yml ps
python scripts\ingest_workflows.py
```

Kết quả mong đợi:

```text
indexed=2061 skipped=0
```

Script đọc đệ quy JSON, lấy metadata từ `name`, `description`, `nodes`, tạo embedding 384 chiều với prefix E5 `passage:`, rồi upsert theo batch vào collection `workflows`. ID UUID5 ổn định nên chạy lại không tạo bản sao.

Dashboard Qdrant: `http://localhost:6333/dashboard`.

## Chạy Search API

Mở terminal thứ hai:

```powershell
cd C:\Users\mtrun\teachonce
.\.rag-venv\Scripts\python.exe -m uvicorn rag.api:app --host 0.0.0.0 --port 8000
```

Mở Swagger: `http://localhost:8000/docs`.

Trong `POST /rag/search`, chọn **Try it out**, dán JSON hợp lệ và nhấn **Execute**:

```json
{
  "query": "Lấy file đính kèm từ Gmail rồi ghi dữ liệu vào Google Sheets",
  "integrations": ["gmail", "google_sheets"],
  "limit": 3
}
```

## Test bằng PowerShell

```powershell
$body = @{
  query = "Lấy file đính kèm từ Gmail rồi ghi dữ liệu vào Google Sheets"
  integrations = @("gmail", "google_sheets")
  limit = 3
} | ConvertTo-Json

Invoke-RestMethod `
  -Method POST `
  -Uri http://localhost:8000/rag/search `
  -ContentType "application/json" `
  -Body $body
```

Kết quả có dạng:

```json
{
  "results": [
    {
      "score": 0.89,
      "name": "Attachments Gmail to drive and google sheets",
      "description": "...",
      "trigger": "gmail_trigger",
      "integrations": ["gmail", "google_sheets"],
      "node_count": 17,
      "raw_ref": "vendor/n8n-workflows/workflows/...json"
    }
  ]
}
```

`score` là độ tương đồng ngữ nghĩa; càng gần `1` càng phù hợp. `raw_ref` là đường dẫn JSON nguồn để tham khảo. RAG chỉ tìm workflow mẫu; không tự chạy workflow và không ghi dữ liệu vào dịch vụ bên ngoài.

## Agent sử dụng RAG

Agent gọi API như một tool:

```json
{
  "name": "search_workflow_examples",
  "arguments": {
    "query": "Đọc file Excel từ Gmail và ghi vào Google Sheets",
    "integrations": ["gmail", "google_sheets"],
    "limit": 3
  }
}
```

Agent dùng kết quả để xác định integration, tham khảo cấu trúc node và tạo workflow mới. Workflow mẫu không được chạy trực tiếp.

## Test tự động

```powershell
python -m pytest tests -q
```

Kết quả hiện tại: `5 passed`.

## Xử lý lỗi thường gặp

- `Address already in use` ở port 8000: API đã chạy; mở lại `http://localhost:8000/docs`.
- `Connection refused` ở port 6333: chạy `docker compose -f docker-compose.rag.yml up -d`.
- `422 JSON decode error`: body phải dùng dấu nháy kép `"`, không dùng dấu nháy đơn.
- Cảnh báo `HF_TOKEN`: Hugging Face chưa đăng nhập; model vẫn chạy local cho demo.

## Chưa nằm trong phạm vi

- Chưa đăng ký API thành tool thật trong Agent.
- Chưa tự sinh workflow n8n từ kết quả tìm kiếm.
- Chưa có frontend riêng; Swagger UI được dùng để demo.
- Chưa có reranking hoặc benchmark chuyên sâu.

## One-shot implementation prompt

> Build a local RAG demo for TeachOnce that loads the n8n workflows from `vendor/n8n-workflows`, preserves the source JSON files, derives searchable metadata from each workflow, creates local `intfloat/multilingual-e5-small` embeddings, stores 384-dimensional vectors and metadata in a Qdrant Docker collection named `workflows`, exposes `POST /rag/search` with Vietnamese natural-language queries and optional integration filters, provides Swagger documentation at `/docs`, and includes tests plus PowerShell commands to ingest the dataset and verify that the most relevant workflow is returned first.
