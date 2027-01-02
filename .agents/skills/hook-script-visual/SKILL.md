---
name: hook-script-visual
description: >-
  Rewrite Facebook hooks (650–750 words), classify 15-second climax tags via hook_classifier.py,
  generate 10 9:16 15s video scripts, and create/gate 10 Frame-0 SV3 images (A1 Vision Gate).
  Use when adapting new hooks, editing custom_hooks/row_*.md, fixing script/Frame-0 staging, or
  preventing visual/audio-tag errors before video rendering.
---

# `hook-script-visual` — Hook, 10 Scripts & Frame-0 Visual Domain Skill

Load **ONLY** this skill when working on Hooks, tag classification, 15s video scripts, `custom_hooks/`, or Frame-0 images — keeps token context focused without loading Novel/CMS/Video-ops rules.

## Permanent Memory (Read FIRST)
- **Bug Ledger & Tag Matrix:** [HOOK_PLAYBOOK_AND_BUG_LEDGER.md](../story-video-pipeline/references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md)
- **Runtime Tag Rules (auto-injected into API):** [hook_tag_rules.json](../story-video-pipeline/references/hook_tag_rules.json)
- **Custom Hook Overrides:** `../story-video-pipeline/references/custom_hooks/row_*.md`
- **Prompt Templates:** [prompt_story_and_hook.md](../story-video-pipeline/references/prompt_story_and_hook.md) & [prompt_video_15s.md](../story-video-pipeline/references/prompt_video_15s.md)

## Core Tools & Commands
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\hook_classifier.py classify --text "..."
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\hook_classifier.py audit-sheet
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py rewrite-hook --story-id "<story_id>"
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py generate-scripts --story-id "<story_id>" --mode 15s
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\image_gen.py generate --story-id "<story_id>" --provider auto
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\validators.py validate-scripts "<scripts_dir>" --mode 15s
```

## Non-Negotiable Rules
1. Always classify tags by the **15-second climax scene**, never opening backstory alone (`#86`, `#148` fix).
2. Keep `SCRIPT XX` and `IMAGE_PROMPTS_JSON[XX]` 1:1 synced on character names, genders, ages, and Frame-0 presence.
3. Enforce Anti-Wax-Statue Crowd (`4–6` blurred staggered adults), NO 1-person solo man phone call (exempt `COVERT_PA1/PA2`), Single-Location Parked-Car Lock, Open-Door No-Knock Lock, Knocked-Down One-Knee Bare-Ground Lock, NO `"daybed"`, NO disembodied doorway hands/watches.
4. **Learning Loop:** When a new staging/hook bug appears → add rule to `hook_tag_rules.json` (or `custom_hooks/row_<N>.md`) + log in `HOOK_PLAYBOOK_AND_BUG_LEDGER.md` + add deterministic check in `validators.py` + run `test_pipeline_backbone.py`.
