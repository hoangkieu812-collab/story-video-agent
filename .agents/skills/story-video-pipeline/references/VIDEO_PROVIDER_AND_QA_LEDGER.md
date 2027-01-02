# Video Rendering, Audio BGM & Post-Batch QA — Permanent Ledger

> **SINGLE SOURCE OF TRUTH FOR VIDEO PROVIDERS, AUDIO MIXING & POST-BATCH QA.**
> Companion files:
> - Deep Visual/Audio Defect Registry (32 patterns + HARD CHECK v2): [`qa_checklist.md`](./qa_checklist.md)
> - Hook/Script/Frame-0 Staging Rules: [`HOOK_PLAYBOOK_AND_BUG_LEDGER.md`](./HOOK_PLAYBOOK_AND_BUG_LEDGER.md)
> - Runtime Scripts: [`batch_runner.py`](../scripts/batch_runner.py), [`flowsmuse_api.py`](../scripts/flowsmuse_api.py), [`mgmuse_api.py`](../scripts/mgmuse_api.py), [`topai_api.py`](../scripts/topai_api.py), [`audio_bgm.py`](../scripts/audio_bgm.py), [`post_batch_qa.py`](../scripts/post_batch_qa.py)

---

## 1. Locked 3-Step Streamlined Video Pool (Updated 2027-01-02)

| Tier | Provider / Model | Price & Concurrency | Routing Role & Guardrail |
| :-: | :--- | :--- | :--- |
| **Tier 1 (Primary)** | **MuseFlows (`muse-video`, `720p 9:16`)** | `~160–187đ/clip`, **`50` workers** | 94.8% pass, ~154s avg. **`strict_flowsmuse_first_attempt: true`**: on outage/low credits, **pause non-H3 queue & probe every `60s`** until recovery. |
| **Drain-only** | **MGMUSE (`muse_video_2`, `720p 9:16`)** | `~170đ/clip`, `12` workers | Drains remaining balance only; **`auto_disable_on_exhausted: true`** (`-> 0` workers permanently). `allow_fallback_retry: false`. |
| **Tier 2 (Single Muse Rescue)** | **TopAI `SV59` (`muse-video-8`)** | `~304đ/clip`, fallback-only (`6` workers) | 71.7% retry rescue rate. Max 1 `PROMPT_ADJUST_NOTE` on API policy error. `SV58` & `SV58-HD` **DROPPED**. `SV62` (`muse-sv1`) is `emergency_only`. |
| **Tier 3 (Priority & Final Rescue)** | **MiniMax H3 `SV33` (`minimax-h3-s8-720p`, `768x1344`)** | `1,620đ/clip`, **`8` workers** | 100% rescue pass. Direct priority for **`h3_priority_rows: [72, 132]`** & auto-detected caught-in-bed affairs (`25–30` spoken words lock). |

---

## 2. Audio BGM & Post-Batch QA Spec

- **Lossless FFmpeg Sidechain BGM (`audio_bgm.py`):** `-c:v copy` (zero re-encoding quality loss), raw renders preserved in `DATA/videos_raw/`.
  - `COVERT_PA1/PA2`: `bgm_vol = 0.11`
  - Expressive Natural (`04–10`): `bgm_vol = 0.21`
  - `_intense` (`01–03`, plus Row 120 `01,02,03,06–10`): `bgm_vol = 0.22` + `+1.5dB @ 3.2kHz` EQ presence boost.
- **3-Tier Post-Batch QA (`post_batch_qa.py`):**
  1. Tier 1 (`FFmpeg` / OpenCV): resolution, duration (`≥14.5s`), bitrate/size (`LOW_MB`), audio tail energy (`last 200ms`), `hard_cut`, `chaotic_cuts`, `frame0_reset_loop`, `static_video`.
  2. Tier 2 (`faster-whisper`): word-level timestamps, speaker `F0` gender checks, 1-word vocative voice-theft scan.
  3. Tier 3 (Selective Vision): `MediaResolution="high"`, `2 FPS` on `08.0–15.0s` (gaze/iris, lip-sync, props, extra characters).

---

## 3. Video Ops & QA Bug Ledger (`V-01`–`V-08`)

| ID | Defect | Root Cause | Permanent Fix |
| :-: | :--- | :--- | :--- |
| **V-01** | **H3 `768x1344` MP4s falsely deleted by auto-heal** | `_quick_auto_heal_check` only whitelisted `720x1280` | Added `"768x1344"` to `_quick_auto_heal_check` in `topai_api.py` (guarded by `test_pipeline_backbone.py`). |
| **V-02** | **72-attempt `frame0_fail` loop on caught-in-bed affairs (`story_1248`)** | Bare-shoulders-under-sheet frames tripped silent Muse repainting across all Muse tiers | `h3_priority_rows: [72, 132]`, `h3_priority_bed_affair_auto: true`, `image_soften_retry_on_policy: false` (`13/14` failed previously). |
| **V-03** | **`SV58` / `SV58-HD` wasted fallback time & money** | Only 12–23% rescue rate and slow queues | Dropped both from `config.json -> topai.modes.15s.model_chain`; kept `SV59` only + `SV62` emergency. |
| **V-04** | **`SV15` frozen static still + burned-in subtitles** | Occasional `muse-video-12` freeze artifact | Prefer `SV59`/`SV62`/`H3`; detect via `static_video` / `low_motion` in A4 Auto-Heal. |
| **V-05** | **Adjacent-tile face bleed on 5×3 contact sheets (`story_566 #06`)** | Zero-gutter contact-sheet tiles let Vision mistake edge of previous frame for a 2nd face | Added `gap=8px` black grid borders + anti-tile-bleed prompt guard in `post_batch_qa.py`. |
| **V-06** | **`LOW_MB` clip hid catastrophic mid-clip reset (`169.FIX #04`)** | 4-frame thumbnail strip missed `10.2s` hard reset (`4.13 MB`, `median_diff=47.2`) | Mandatory 15-frame (1 fps) inspection for every `LOW_MB` clip (`<5.0 MB` 720p / `<14.0 MB` 1080p). |
| **V-07** | **Blind fixed `9.5–15s` F0 window caused false voice-mismatch flags** | Double-beat endings had natural speaker overlap | Switched to per-segment Whisper `F0` analysis instead of blind fixed window. |
| **V-08** | **Exhausted MGMUSE kept grabbing jobs or stalling pool** | Pool didn't disable wallet permanently on `credit_balance_exhausted` | `_disable_mgmuse_locked()` in `batch_runner.py` permanently drops MGMUSE workers to `0`. |

---

## 4. How to Record a New Video/QA Lesson
1. Add the **visual/audio pattern** (if content/staging) to [`qa_checklist.md`](./qa_checklist.md) or [`HOOK_PLAYBOOK_AND_BUG_LEDGER.md`](./HOOK_PLAYBOOK_AND_BUG_LEDGER.md).
2. Add any **provider/routing/FFmpeg/QA-detector defect** as **`V-XX`** in this ledger.
3. Mirror any hard routing/config invariant inside `test_pipeline_backbone.py`.
