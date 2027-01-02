---
name: video-render-qa
description: >-
  Manage the 3-step streamlined hybrid video pool (MuseFlows 50w -> TopAI SV59 -> MiniMax H3 SV33),
  lossless FFmpeg sidechain BGM mixing, A4 auto-heal, and 3-tier post-batch QA (FFmpeg + Whisper +
  selective Vision / HARD CHECK v2). Use when rendering videos, checking provider outages, tuning BGM,
  or running deep post-batch video QA.
---

# `video-render-qa` — Hybrid Video Rendering, BGM & 3-Tier QA Skill

Load **ONLY** this skill for video provider routing, retries, BGM mixing, or post-batch MP4 auditing.

## Permanent Memory (Read FIRST)
- **Provider Routing, Economics & Bug Ledger (`V-01`–`V-08`):** [VIDEO_PROVIDER_AND_QA_LEDGER.md](../story-video-pipeline/references/VIDEO_PROVIDER_AND_QA_LEDGER.md)
- **32-Pattern Visual/Audio Defect Registry & HARD CHECK v2:** [qa_checklist.md](../story-video-pipeline/references/qa_checklist.md)

## Locked Provider Waterfall
1. **Tier 1:** **MuseFlows** (`muse-video`, `~160–187đ`, `50` workers, `strict_flowsmuse_first_attempt: true` — pauses & probes every `60s` on outage). **MGMUSE** (`~170đ`) drains remaining balance only and auto-disables permanently (`-> 0`).
2. **Tier 2:** **TopAI `SV59`** (`muse-video-8`, `~304đ`, `6` fallback-only workers; `SV58/SV58-HD` dropped; `SV62` emergency only; `image_soften_retry_on_policy: false`).
3. **Tier 3:** **MiniMax H3 `SV33`** (`minimax-h3-s8-720p`, `1,620đ`, `768x1344`, `8` workers — direct priority for `row 72`, `row 132`, caught-in-bed affairs + 100% emergency rescue).

## Core Commands
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\post_batch_qa.py --latest-batch --vision --whisper
```

## Learning Loop
When a new render/audio/QA defect is confirmed → record pattern in `qa_checklist.md` (or `V-XX` in `VIDEO_PROVIDER_AND_QA_LEDGER.md`) + update `post_batch_qa.py` / `topai_api.py` / `batch_runner.py` + run `test_pipeline_backbone.py`.
