# TeachOnce Data Logic README

Tài liệu này tóm tắt phần data logic đã chuẩn bị cho backend MVP: schema, data mẫu, cách lưu rrweb với MinIO, và cách tự kiểm tra bằng PowerShell.

## Files đã tạo/cập nhật

| File | Mục đích |
|---|---|
| `backend/db/schema.sql` | Schema tham chiếu cho MVP backend. Dùng để thống nhất bảng/field và quan hệ dữ liệu. |
| `backend/docs/database-schema.md` | Giải thích từng bảng/collection và vì sao cần bảng đó. |
| `backend/docs/schema-overview.svg` | Ảnh tổng quan toàn bộ schema và luồng dữ liệu. |
| `backend/docs/example/mongodb-minio-recording-sample.json` | Data mẫu cho team xem cách MongoDB metadata trỏ sang MinIO object. |
| `backend/scripts/check-schema.ps1` | Kiểm tra schema có đủ bảng/field quan trọng. |
| `backend/scripts/check-sample-data.ps1` | Kiểm tra data mẫu có đúng cấu trúc và ref không bị sai. |
| `.gitignore` | Ignore `.venv/` để không commit môi trường Python local. |

## Ý tưởng lưu trữ

Project dùng hướng **MongoDB + MinIO**:

- MongoDB lưu metadata và JSON nhỏ: user, workspace, session, workflow, test run, approval, audit.
- MinIO lưu file lớn: rrweb replay JSON, screenshot, sample input, workflow export về sau.
- Các field như `rrwebRef`, `imageRef`, `sampleInputRef` là object key trỏ sang MinIO.

Không lưu raw `rrweb_events` trực tiếp trong database. Database chỉ giữ `rrweb_recordings.rrwebRef`, còn raw replay nằm trong MinIO.

## Luồng dữ liệu chính

1. User record task trong frontend bằng rrweb.
2. Raw rrweb replay được lưu vào MinIO.
3. Backend lưu metadata (kèm `rrweb_ref`, trạng thái Privacy Review, `locale`/`timezone`) vào `recording_sessions`.
4. Backend chuyển rrweb thành action chuẩn hoá trong `recorded_events` (đúng field bắt buộc của `NormalizedAction`, phần còn lại gói trong `payload` jsonb thay vì tách nhiều cột).
5. Backend đóng gói `recorded_events` của session thành một `Structured Interaction Packet v1` gửi cho AI.
6. AI trả về Process Draft/Clarification, backend lưu thành `business_phases` và các cột `goal_*` trên `workflow_specifications`.
7. Sau khi user xác nhận, AI trả về Workflow IR + n8n Artifact; backend lưu vào `workflow_specifications.steps_json`/`n8n_workflow_json` (lưu nguyên JSON, không tách cột version/validation riêng).
8. Workflow được chạy thử trong `test_runs`.
9. Nếu có side effect thật, hệ thống tạo `approvals`.
10. Khi được duyệt, workflow chạy thật và ghi vào `executions`.
11. Các hành động quan trọng được lưu trong `audit_events`.

Bản này đã được rút gọn theo phản hồi của team (14 bảng ban đầu bị đánh giá là overkill cho hackathon): gộp `rrweb_recordings`/`goal_summaries` vào bảng cha, bỏ `recording_phases` (dùng 2 cột đơn giản thay vì bảng revision riêng) và bỏ `screen_captures` (chưa cần cho demo). Chi tiết field-by-field nằm trong [`database-schema.md`](database-schema.md).

## Cách xem ảnh schema

Mở file này bằng browser:

```powershell
Start-Process backend\docs\schema-overview.svg
```

## Cách xem data mẫu

```powershell
Get-Content backend\docs\example\mongodb-minio-recording-sample.json
```

Xem danh sách MongoDB collections trong sample:

```powershell
(Get-Content backend\docs\example\mongodb-minio-recording-sample.json | ConvertFrom-Json).mongoCollections.PSObject.Properties.Name
```

Xem các MinIO objects trong sample:

```powershell
(Get-Content backend\docs\example\mongodb-minio-recording-sample.json | ConvertFrom-Json).minioObjects | Select-Object bucket, objectKey, contentType
```

## Cách test

Chạy từ root project:

```powershell
cd C:\Users\mtrun\teachonce
powershell -NoProfile -ExecutionPolicy Bypass -File backend\scripts\check-schema.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File backend\scripts\check-sample-data.ps1
```

Kết quả mong đợi:

```text
Schema check passed
Sample data check passed
Collections checked: 14
MinIO objects checked: 4
```

`check-sample-data.ps1` vẫn kiểm tra data mẫu theo shape 14-collection cũ (`rrweb_recordings`, `goal_summaries`, `screen_captures` tách riêng) — **chưa đồng bộ** với `schema.sql`/`database-schema.md` đã rút gọn còn 11 bảng. Đây là việc tồn đọng cần làm ở lượt sau: viết lại `mongodb-minio-recording-sample.json` và `check-sample-data.ps1` theo đúng 11 bảng mới.

## Ghi chú MVP

- Chưa cần `workflow_versions`; MVP lưu workflow hiện tại trong `workflow_specifications.n8n_workflow_json`.
- Chưa cần `workspace_members` hoặc sharing table.
- Chưa cần bảng riêng cho connector catalog; capability/credential type được validate ở tầng ứng dụng theo `ai/capability-catalog/mvp-capabilities.json`, không phải bảng/FK riêng.
- Chưa test integration thật với MongoDB/MinIO; hiện tại là test offline để team review data shape nhanh.
- Các cột `goal_*` trên `workflow_specifications` chưa được đối chiếu với `ai/schemas/clarification.schema.json` — coi là tạm thời.
- Demo path xác nhận theo capability catalog là **Gmail → Google Sheets**, không phải Outlook/Excel như ví dụ ở README gốc.
- `mongodb-minio-recording-sample.json` và `check-sample-data.ps1` còn theo shape 14-collection cũ, chưa cập nhật theo schema rút gọn (xem ghi chú ở mục "Cách test").
