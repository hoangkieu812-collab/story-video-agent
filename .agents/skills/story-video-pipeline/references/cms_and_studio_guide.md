# Studio & CMS Browser Automation Runbook

## 1. Video Generation — `https://topai.io.vn/tools/studio-video-ai`

### Required Image Generation Settings (`SV3 - GPT Image 2.6 Pro`)
- **Model ưu tiên:** `gpt-image-2.6-pro` (`sv3`, `65đ`/ảnh, `aspect_ratio: 9:16`, `n: 1`)
- **Dự phòng tự động:** `gpt-image-2.6-pro/image-2` (`sv3`, `65đ`) -> `gpt-image-2.6-pro/image` (`sv3`, `65đ`) -> `gemini-image` (`sv7`, `81đ`)
- **Nguồn prompt:** Tự động dựng cho từng `script_01.txt`..`script_10.txt` từ `config.json["topai_image"]["prompt_template"]`.

### Required Studio Settings (Priority Model — `15s` Default)
- **Gói ưu tiên 1 (`SV20`):** `H3 Minimax VIP · SV20` (`minimax-h3-3`, `15s`, `720p`, `950đ`)
- **Gói ưu tiên 2 (`SV3`):** `H3 Minimax Turbo · 720p` (`minimax-h3-turbo`, `15s`, `720p`, `910đ`)
- **Tỉ lệ khung (Aspect Ratio):** `9:16`
- **Thời lượng (Duration):** `15s` (bộ `20s` `SV20` -> `SV4` vẫn được giữ lại khi gọi `--mode 20s`)

### Automatic Fallback & Pause/Retry Policy (`SV20` -> `SV3 720p`, or `SV20` -> `SV4` for `20s`)
- **Priority & Fallback (`15s` default):**
  1. Try `SV20` (`minimax-h3-3`, `15s`) -> `SV3` (`minimax-h3-turbo`, `720p`, `15s`, `< 1,500đ/vid`).
  2. **If all tiers in `model_chain` are under maintenance / unavailable:** pause and re-check every **10 minutes (`600s`)**.
  3. **If generation returns an error:** try remaining healthy tiers; after **3 consecutive errors**, pause for **20 minutes (`1,200s`)** before resuming (repeating 3 errors -> 20m pause until all 10 succeed).
  4. **Every ~1 hour (`3,600s`)** while running on a fallback tier (`SV3`), re-check higher-priority tiers once and switch back if healthy.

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
