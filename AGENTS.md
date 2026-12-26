# Agent Instructions — Story-to-Video & Web Publishing Pipeline

This workspace is dedicated to the **Story-to-Video & Web Publishing Agent** and is compatible with both **Antigravity** and **OpenAI Codex** across multiple machines.

## Active Pipeline Skill
- Location: `.agents/skills/story-video-pipeline/SKILL.md`
- Whenever the user asks to process, adapt, generate videos for, or publish stories from CSV or Google Sheets, load `.agents/skills/story-video-pipeline/SKILL.md` and ONLY the needed reference for the active mode: `references/prompt_story_and_hook.md` plus `references/prompt_video_15s.md` (`--mode 15s`, default and active mode; keep `references/prompt_video_20s.md` only when `--mode 20s` is explicitly requested).
- Active workflow:
  - **Primary (when `openai.enabled` is `true` in `config.json`):** OpenAI-compatible Responses API (`scripts/openai_content.py`) for Hook (`default_model` + `default_reasoning_effort`), 10 Scripts (`--mode 15s`), and Full Novel (`novel_model` + `novel_reasoning_effort`, stateless `input`-history fallback supported for proxy gateways); **TopAI Image API (`SV3 - GPT Image 2.6 Pro`)** via `scripts/image_gen.py --provider topai` for 10 Frame-0 images (runs in parallel with Novel via `openai_content.py run-part1 --publish --with-video --compact`, launching **TopAI Video API** `3×SV58 + 3×SV59 + 4×SV62` Muse Video 2 for `15s` immediately after Frame-0 images finish, concurrently with Blueprint/Novel/Audit/CMS); **Playwright** via `scripts/cms_publisher.py` (called automatically by `publish-part1`) for CMS publishing (prefixing Chapter 1 slug with `<N>-`); export folders (`<N>.<DD+MM+HH+mm>`) and 3 text files (`<N>.hook.txt`, `<N>.<TITLE>.txt`, `<N>.link.txt`) prefixed with story number at root, while `images/`, `check.txt`, and `<N>.gpt_models.txt` are stored inside `DATA/` (controlled by `config.json` `export_*` flags) without forcing rewrites.
  - **Fallback (when `openai.enabled` is `false` or API unavailable):** ChatGPT Browser (`chatgpt.com`) subagents (`A1`/`A2` on `6 High`, `B`/`C` on `Instant`).
- Token efficiency: Always use `--compact` on `pipeline_manager.py` / `openai_content.py run-part1` and avoid reading long generated `.txt` files (`hook.txt`, `script_*.txt`, `full_story.txt`) into agent context unless debugging a failure.

## Multi-Machine Portability & Updates
- All model IDs, image prompt templates (`topai_image`), and TopAI N-tier video priority chains (`3×SV58 + 3×SV59 + 4×SV62` Muse Video 2 for `15s`) live in `.agents/skills/story-video-pipeline/config.json` — update settings there without editing Python scripts.
- All machine secrets (`topai_api_key`, `openai_api_key`, `cms_username`, `cms_password`) live strictly in gitignored `.agents/skills/story-video-pipeline/config.local.json` (never commit secrets).
- On a new machine, run `.\setup.ps1` to create `.venv`, install `requirements.txt`, and bootstrap `config.local.json` from `config.local.example.json`.
- Always execute pipeline scripts with the local virtual environment:
  - Windows: `.venv\Scripts\python.exe`
  - Required packages: `requests`, `pillow`, `numpy`, `playwright` (see `requirements.txt` / `setup.ps1`)
- Keep each story's `DATA/state.json` (inside `Documents\VIDEO AI\<DD+MM+HH+mm>...`) and `runs/story_pipeline/manifest.json` updated at every checkpoint so interrupted runs resume cleanly without regenerating completed chapters, images, or paid videos.
