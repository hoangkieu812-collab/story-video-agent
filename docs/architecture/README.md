# Story-Video Agent — Architecture Atlas

Bộ sơ đồ kiến trúc chuẩn, có thể mở xem trực tiếp hoặc tái xuất ảnh độ phân giải cao sau mỗi lần nâng cấp pipeline.

## Các file trong thư mục
- [`PIPELINE_ARCHITECTURE_ATLAS.html`](./PIPELINE_ARCHITECTURE_ATLAS.html) — Bản tương tác (mở bằng trình duyệt, chuyển tab từng sơ đồ hoặc in PDF).
- [`render_diagrams.py`](./render_diagrams.py) — Script Playwright xuất 4 ảnh PNG nét cao (`3040px` ngang, `2× Retina`).
- **4 ảnh sơ đồ chính:**
  1. `01_end_to_end_pipeline.png` — Toàn cảnh dây chuyền 2-Pipeline song song.
  2. `02_skills_and_ledgers_map.png` — Kiến trúc 1 Orchestrator + 5 Domain Skills + 4 Sổ cái + 2 Runtime Rule JSONs.
  3. `03_self_improving_loop.png` — Vòng lặp tự học & tiến hóa (chống "trang giấy trắng").
  4. `04_novel_retention_audit_engine.png` — Chi tiết dây chuyền Novel & kiểm thử `audit-novel` 2 tầng.

## Cách cập nhật & xuất lại ảnh sau này
```powershell
.\.venv\Scripts\python.exe .\docs\architecture\render_diagrams.py
```
