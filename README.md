# Story-to-Video & Web Publishing Agent

> **Tra cứu nhanh:** [COMMANDS_CHEATSHEET.md](./COMMANDS_CHEATSHEET.md) (bảng câu lệnh tiếng Việt: `/meditate`, `/ruminate`, QA, batch) · [PIPELINE_ARCHITECTURE_ATLAS.html](./docs/architecture/PIPELINE_ARCHITECTURE_ATLAS.html) (sơ đồ kiến trúc trực quan).

Pipeline tự động chuyển thể hook từ Google Sheet (`Content AI`) thành trọn bộ truyện + 10 video `15s` dọc `9:16` xuất ra `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 2`, xuất bản CMS (`htc1.danhngon.pro`) và tổng hợp 2 tab EN/VI vào `G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx`.

## Kiến trúc 2 dây chuyền tách biệt (`batch_runner.py`)
1. **Dây chuyền Content (`--parallel 6`, bộ đệm `--buffer 100` truyện):**
   - Chọn hook sạch từ `Content AI` (tự bỏ qua `SKIP_HOOK = X`, đọc cột tag `I:T`).
   - Viết Hook (650–750 từ) → 10 Script `15s` → song song 10 ảnh Frame-0 (`SV3` + A1 Vision Gate) và Tiểu thuyết 8 chương → Logic Audit → xuất bản CMS (`<N>-chapter-1-...`).
   - Xong Part 1 lập tức đẩy 10 clip vào Hồ Video Toàn Cục, không bị kẹt chờ video.
2. **Hồ Video Hybrid Toàn Cục (`--mgmuse-workers 12 --topai-workers 8`):**
   - **12 worker MGMUSE (`170đ/clip`, `max_wait=1500s`):** Luôn chạy kín ~98–100%.
   - **8 worker TopAI `SV59` (`304đ/clip`, đặt `0` nếu muốn siêu tiết kiệm):** Chạy song song luồng tràn & cứu lỗi tức thì; tự nhường 12 clip cuối batch cho MGMUSE.
   - **Fallback 2 tầng gọn nhẹ:** `Pass 0 (MGMUSE → SV59)` → nối `PROMPT_ADJUST_NOTE` → `Pass 1 (MGMUSE → SV59; SV62 K1 chỉ cứu hộ khi SV59 bảo trì)`.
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
# Chạy batch 80 truyện (2 dây chuyền tách biệt + Hybrid 12 MGMUSE + 8 SV59)
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 80 --parallel 6 --compact
# Hoặc chỉ xả video cho các truyện Part 1 đang chờ
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos
```
