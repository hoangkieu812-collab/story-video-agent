# Agent Instructions — Story-to-Video & Web Publishing Pipeline

Workspace for the **Story-to-Video & Web Publishing Agent** (Antigravity & OpenAI Codex).

## Active Skill & Architecture
- Skill: `.agents/skills/story-video-pipeline/SKILL.md`
- Single source of truth: `.agents/skills/story-video-pipeline/config.json`
- Secrets (gitignored): `.agents/skills/story-video-pipeline/config.local.json` (`mgmuse_api_key`, `topai_api_keys`, `openai_api_key`, `cms_username`, `cms_password`).
- **Decoupled 2-Pipeline Batch Architecture (`batch_runner.py`):**
  1. **Content Producer Pool** (`--parallel 6`, `--buffer 100`): OpenAI-compatible API (`openai_content.py`) + TopAI `SV3` Frame-0 images (`image_gen.py` + A1 Vision Gate) + 8-chapter Novel + Logic Audit + Playwright CMS publisher (`cms_publisher.py`).
  2. **Hybrid Global Video Pool** (`--mgmuse-workers 12` + `--topai-workers 8`): 12 MGMUSE Priority Workers (`muse_video_2`, `170đ`, `1500s` wait) + 8 TopAI `SV59` Hybrid/Fallback Workers (`304đ`, emergency `SV62 K1`) with strict 2-tier fallback and A4 FFmpeg Auto-Heal.
- **Export root:** `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 1/2` + master 2-tab Excel `G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx`.
- **Token hygiene:** Always pass `--compact`; never read long `.txt` story files (`hook.txt`, `full_story.txt`) unless debugging a failure. Always run Python via `.venv\Scripts\python.exe`.
