# Story-to-Video & Web Publishing Agent

> **Tra cứu nhanh:** [COMMANDS_CHEATSHEET.md](./COMMANDS_CHEATSHEET.md) (bảng câu lệnh tiếng Việt: `/meditate`, `/ruminate`, QA, batch) · [PIPELINE_ARCHITECTURE_ATLAS.html](./docs/architecture/PIPELINE_ARCHITECTURE_ATLAS.html) (sơ đồ kiến trúc trực quan).

Pipeline tự động chuyển thể hook từ Google Sheet (`Content AI`) thành trọn bộ truyện + 10 video `15s` dọc `9:16` xuất ra `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 2`, xuất bản CMS (`htc1.danhngon.pro`) và tổng hợp 2 tab EN/VI vào `G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx`.

## Kiến trúc 2 dây chuyền tách biệt (`batch_runner.py`)
1. **Dây chuyền Content (`--parallel 32`, bộ đệm `--buffer 100` truyện):**
   - Chọn hook sạch từ `Content AI` (tự bỏ qua `SKIP_HOOK = X`, đọc cột tag `I:T`).
   - Viết Hook (650–750 từ) → 10 Script `15s` → song song 10 ảnh Frame-0 (`SV3` + A1 Vision Gate) và Tiểu thuyết 8 chương (`gpt-6.3-astra`, target `2,150w/ch` + tự nạp `novel_learned_rules.json`) → Logic Audit 2 tầng → xuất bản CMS (`<N>-chapter-1-...`).
   - Xong Part 1 lập tức đẩy 10 clip vào Hồ Video Toàn Cục, không bị kẹt chờ video.
2. **Hồ Video 3 Bước Gọn Nhẹ (`--flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0`):**
   - **Bước 1 — MuseFlows (`50w`, `~160–187đ/clip`, `94.8%` pass):** Ưu tiên số 1, có cổng chờ tự động (`60s` probe) khi bảo trì/hết credit. `MGMUSE (12w)` chỉ xả nốt số dư ví rồi tự tắt vĩnh viễn (`-> 0`).
   - **Bước 2 — TopAI `SV59` (`~304đ/clip`, `6` fallback-only workers):** Đã bỏ `SV58` / `SV58-HD`; `SV62` chỉ cứu hộ khẩn cấp khi `SV59` bảo trì; tối đa 1 `PROMPT_ADJUST_NOTE` khi lỗi policy API (`image_soften_retry_on_policy: false`).
   - **Bước 3 — MiniMax H3 `SV33` (`1.620đ/clip`, `8w`, `100%` pass):** Ưu tiên thẳng cho `rows [72, 132]` & hook ngoại tình bắt tại giường (`caught-in-bed`), và cứu hộ khẩn cấp cuối cùng.
   - Đủ `10/10` video tự chốt `-part 1 → -part 2`, ghi `DATA/check.txt`, cập nhật Sheet & đồng bộ `TONG_HOP_SCRIPT.xlsx`.

## Cài đặt & chuyển sang máy khác (Windows)
1. Clone repo và chạy script cài đặt tự động (tạo `.venv`, cài toàn bộ thư viện kể cả `openpyxl`, `imageio-ffmpeg`, `faster-whisper` và trình duyệt Chromium cho Playwright):
```powershell
git clone https://github.com/hoangkieu812-collab/story-video-agent.git
cd story-video-agent
.\setup.ps1
```
2. Điền API key & tài khoản vào `.agents\skills\story-video-pipeline\config.local.json` (file này được gitignore, không đẩy lên GitHub):
   - `mgmuse_api_key` / `mgmuse_api_keys`
   - `topai_api_keys`
   - `openai_api_key`
   - `cms_username`, `cms_password`
   - `export_base_dir` *(tùy chọn)*: để trống sẽ dùng `G:\VIDEO AI` nếu máy có ổ `G:`, hoặc tự động rơi về `Documents\VIDEO AI` nếu máy không có ổ `G:`.
3. Mở thư mục `story-video-agent` trong **Antigravity** (hoặc Codex), bật plugin **Google Sheets (`gsheets`)** và đăng nhập tài khoản Google có quyền chỉnh sửa Sheet `Content AI`.
4. Chạy pipeline:
```powershell
# Chạy batch mới (2 dây chuyền tách biệt: Content 32w + MuseFlows 50w → SV59 → H3 SV33)
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 195 --parallel 32 --buffer 100 --flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0 --compact
# Hoặc chỉ xả video cho các truyện Part 1 đang chờ
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos
```
