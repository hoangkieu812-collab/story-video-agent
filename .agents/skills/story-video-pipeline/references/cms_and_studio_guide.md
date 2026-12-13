# Studio & CMS Browser Automation Runbook

## 1. Video Generation — `https://topai.io.vn/tools/studio-video-ai`

### Required Studio Settings (Priority Model)
- **Gói ưu tiên (Priority Package):** `H3 Minimax VIP · SV20`
- **Chế độ (Mode):** `AI tự sinh thoại&âm`
- **Tỉ lệ khung (Aspect Ratio):** `9:16`
- **Độ phân giải (Resolution):** `720HD`
- **Thời lượng (Duration):** `20s` (bắt buộc)

### Automatic Fallback & Hourly Priority Re-check Policy
- **When priority model fails or hits quota** (e.g., `H3 Minimax VIP · SV20` daily `18–20s` quota sold out, server error, maintenance):
  1. Record the failure timestamp in `state.json` (`last_priority_check_at`).
  2. Inspect all available video models/packages in the `topai.io.vn` studio dropdowns and `Công cụ AI` video tools menu.
  3. Automatically select an eligible fallback model that meets ALL constraints:
     - Supports **20s duration** (`20 giây`)
     - Supports **9:16** vertical aspect ratio and reference image + prompt/script
     - Price per video is strictly **`< 1,500đ / vid`** (`< 1500đ`)
  4. **Every ~1 hour (3,600 seconds)** since `last_priority_check_at`, re-check the priority model (`H3 Minimax VIP · SV20`) once before continuing with the fallback model. If `H3 Minimax VIP · SV20` works again, switch back immediately.

### Per-Video Procedure (`01` through `10`)
1. Stage `runs/story_pipeline/<story_id>/images/frame_01.png` .. `frame_10.png` into `<Artifact Directory Path>/browser_sandbox/uploads/` right before invoking/messaging the `browser` subagent (`Model: "flash"`).
2. Navigate to `https://topai.io.vn/tools/studio-video-ai`.
3. Verify user session is signed in.
   - If redirected to login or if CAPTCHA / 2FA / credit exhaustion appears, **stop immediately** and ask the user to log in / solve CAPTCHA / top up in the browser pane, then resume via `send_message` on the same `conversationId`.
4. Confirm/select the 5 required parameters above (`H3 Minimax VIP · SV20`, `AI tự sinh thoại&âm`, `9:16`, `720HD`, `20s`).
5. For each `i` in `01..10` (skipping any already recorded as `"done"` in `state.json`):
   - Upload bare filename `frame_<i>.png` as the reference image (`setInputFiles` / file chooser).
   - Paste the exact prompt/script text from `scripts/script_<i>.txt`.
   - Click Generate / Create and wait for the render job to finish.
   - Download the finished `.mp4` file and record its download filename/path.
   - **Retry policy:** If rendering fails, errors out, or times out, retry that specific `script_<i>` up to **3 attempts**. If it still fails after 3 attempts, mark `video_<i>` as `"failed"` in `state.json` and report the exact error so remaining scripts aren't lost.
6. Move/copy all downloaded `.mp4` files into `runs/story_pipeline/<story_id>/videos/video_01.mp4` ... `video_10.mp4`.

---

## 2. Full Story Publishing — `https://htc1.danhngon.pro/login`

### Credentials
- **URL:** `https://htc1.danhngon.pro/login`
- **Username:** `admin`
- **Password:** `admin123@`
*(Read from `config.json` in case user updates them later.)*

### Exact CMS Steps
1. Open a fresh `browser` subagent (`Model: "flash"`). Stage one selected image (e.g., `frame_01.png` -> `featured.png`) into `<Artifact Directory Path>/browser_sandbox/uploads/` if needed for upload.
2. Log in at `https://htc1.danhngon.pro/login` with `admin` / `admin123@` (lands on **Dashboard**).
3. In the left navigation menu, click **Posts**.
4. Click the **new post** (or **New Post**) button.
5. Fill out the form in order:
   - **Featured image URL:** Set/upload one of the 10 generated images (use the upload/media selector next to Featured image URL if local file upload is supported, or uploaded media URL).
   - **Title:** Paste the uppercase story title from `title.txt`.
   - **content mode:** Select **`chapter`**.
   - **Intro/description:** Paste the entire full story text from `full_story.txt` (`CHAPTER 1:...` through `THE END`).
   - Check the **`Keep chapter name`** checkbox below.
   - Click **`Analyze chapters`**.
   - Click **`Apply image to all`**.
   - Click **`Save`**.
6. On the resulting posts list table (where rows appear as `Chapter 6: ...` down to `Chapter 1: ...`):
   - Locate the **`Chapter 1: ...`** row belonging to this newly created story.
   - Click the **copy short link** clipboard icon (blue clipboard icon between the eye icon and link/send icons on the Chapter 1 row).
   - Retrieve the copied URL (from clipboard or toast/link attribute) and verify it is a valid `http(s)://...` link.
7. Save `runs/story_pipeline/<story_id>/story_link.txt` via `pipeline_manager.py write-link`:
   ```text
   FULL STORY HERE 👇👇👇
   <copied_short_link>
   ```
8. Update `state.json` and `manifest.json` (`status = "published"`, `story_url = "<copied_short_link>"`), and update the Google Sheet row if using an online spreadsheet.
