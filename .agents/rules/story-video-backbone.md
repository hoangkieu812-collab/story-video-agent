# Story-Video Pipeline — Permanent Knowledge Backbone Rule

Whenever working inside `story-video-agent` on hooks, tags, prompts, video generation, or QA:

1. **Always consult the Master Backbone first:** Read `.agents/skills/story-video-pipeline/references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md` before adding/tagging new hooks, modifying prompt templates, or adding `references/custom_hooks/row_*.md`.
2. **Use `hook_classifier.py` for ALL new hooks & Sheet tag audits:** Never guess tags from memory or opening backstory alone — always classify based on the **15-second climax scene** using `.venv/Scripts/python.exe .agents/skills/story-video-pipeline/scripts/hook_classifier.py` (`classify` or `audit-sheet`).
3. **Preserve locked production invariants:**
   - Provider routing: `MGMUSE (12w, ~170đ) ≈ MuseFlows (10w) → TopAI Muse (~304đ) → Pass 1 PROMPT_ADJUST_NOTE → Tier-2 Image Soften → Final Emergency H3 SV33 (1.620đ)`. Route H3 priority strictly for `row 72` (`Hook #87`).
   - Video style: 3 `_intense` (`01–03`, max 1 raised beat, zero `"Hah!"`, zero phantom table slams) + 7 Expressive Natural (`04–10`), Evidence-Driven Beat-2 Breakdown, Director-Driven Natural Editing (`0–2` cuts; `0` on `COVERT`/`SHOULDER_TOUCH`), Anti-Wax-Statue Crowd (`4–6` staggered blurred guests, `85mm f/1.8`), FFmpeg sidechain BGM (`0.11` covert / `0.21` natural / `0.22` `_intense`).
   - High-CTR & Physics Locks: NO 1-person solo man phone call (exempt `COVERT_PA1/PA2`), Single-Location 15s + Parked-Car Lock, Open-Door No-Knock Lock, Knocked-Down One-Knee Bare-Ground Posture (ban vague `"lies"` & foreground chairs), ban `"daybed"`, far-shoulder outer-deltoid anti-choking touch on `SHOULDER_TOUCH`.
4. **Always run the backbone regression test after editing rules, prompts, or scripts:**
   `.venv\Scripts\python.exe .agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py`
