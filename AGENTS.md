# Agent Instructions — Story-to-Video & Web Publishing Pipeline

This workspace is dedicated to the **Story-to-Video & Web Publishing Agent** and is compatible with both **Antigravity** and **OpenAI Codex**.

## Active Pipeline Skill
- Location: `.agents/skills/story-video-pipeline/SKILL.md`
- Whenever the user asks to process, adapt, generate videos for, or publish stories from CSV or Google Sheets, load and follow `.agents/skills/story-video-pipeline/SKILL.md` and its references (`references/docx_prompts.md`, `references/cms_and_studio_guide.md`).

## Python Environment & Conventions
- Always execute pipeline scripts with the local virtual environment:
  - Windows: `.venv\Scripts\python.exe`
  - Required packages: `requests`, `pillow`, `numpy`, `playwright` (see `requirements.txt` / `setup.ps1`)
- Never hardcode or commit secrets (`config.local.json` holds `topai_api_key`).
- Keep `runs/story_pipeline/<story_id>/state.json` and `runs/story_pipeline/manifest.json` updated at every checkpoint so interrupted runs resume cleanly without regenerating completed chapters, images, or paid videos.
