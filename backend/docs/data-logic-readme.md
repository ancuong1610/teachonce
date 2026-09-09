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
3. Backend lưu metadata vào `recording_sessions` và `rrweb_recordings`.
4. Screenshot được lưu vào MinIO, metadata nằm trong `screen_captures`.
5. Hệ thống chuyển rrweb thành business events trong `recorded_events`.
6. AI/logic gom events thành `business_phases` và `goal_summaries`.
7. Workflow chính nằm trong `workflow_specifications`, gồm `steps_json` và `n8n_workflow_json`.
8. Workflow được chạy thử trong `test_runs`.
9. Nếu có side effect thật, hệ thống tạo `approvals`.
10. Khi được duyệt, workflow chạy thật và ghi vào `executions`.
11. Các hành động quan trọng được lưu trong `audit_events`.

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

## Ghi chú MVP

- Chưa cần `workflow_versions`; MVP lưu workflow hiện tại trong `workflow_specifications.n8n_workflow_json`.
- Chưa cần `workspace_members` hoặc sharing table.
- Chưa cần bảng riêng cho connector catalog; để trong code/config cho tới khi danh sách connector lớn hơn.
- Chưa test integration thật với MongoDB/MinIO; hiện tại là test offline để team review data shape nhanh.
