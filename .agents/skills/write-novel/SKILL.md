---
name: write-novel
description: >-
  Architect high-retention 6–10 chapter serialized American English novel Blueprints and generate
  full novels (default 8 chapters, ~2,150 words/ch via gpt-6.3-astra) with Python-sampled
  cliché-free character names, strict Hook payoff in Chapter 1, diverse anti-fake-out cliffhangers,
  and runtime injection of learned novel rules. Use when designing, tuning, or writing novels.
---

# `write-novel` — High-Retention Serialized Novel Writing Skill

Load **ONLY** this skill when working on Blueprint generation, full-novel prose, pacing, retention curves, word budgets, or character naming — avoids loading Video/Image/BGM context.

## Permanent Memory (Read FIRST)
- **Novel Knowledge Backbone & Bug Ledger (`N-01`–`N-12`):** [NOVEL_PLAYBOOK_AND_BUG_LEDGER.md](../story-video-pipeline/references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md)
- **Runtime Learned Rules (auto-injected into EVERY GPT API call):** [novel_learned_rules.json](../story-video-pipeline/references/novel_learned_rules.json)
- **Companion QA Skill:** [audit-novel/SKILL.md](../audit-novel/SKILL.md)

## Locked Production Defaults
- Model: **`gpt-6.3-astra`** (`blueprint`: `high`, `novel`: `medium`, `audit`: `high`).
- Chapters: `8` (supports `6–10`).
- Target words/chapter: **`2,150`** (`chapter_min_words: 2000`, `chapter_max_words: 2800`, hard ceiling `2,700`).
- New character names: automatically sampled per `story_id` from 240 curated names (`_sample_blueprint_name_pool()`, 6M + 6F + 6 surnames; excludes `Daniel, Claire, Evan, Nora, Elena, Mercer, Bennett, Tessa, Caleb, Hale, Vance`, etc.).

## Core Commands
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py generate-blueprint --story-id "<story_id>"
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py generate-novel --story-id "<story_id>"
# Isolated A/B run (leaves G:\VIDEO AI\ & manifest.json untouched):
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py generate-blueprint --story-dir "<dir>" --model gpt-6.3-astra --effort high --key-index 4
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py generate-novel --story-dir "<dir>" --model gpt-6.3-astra --effort medium --key-index 4
```

## Non-Negotiable Rules & Learning Loop
1. Chapter 1 **must** reach `<HOOK>` climax by ~55–65% and advance **past** `<HOOK>` in the final 35–45%.
2. Every non-final chapter uses a distinct cliffhanger type + concrete `next_chapter_payoff_contract` (zero fake-outs, zero sleep/Monday endings, zero premature arrest in Ch 5–6).
3. Every call to `generate-blueprint` / `generate-novel` automatically injects `<LEARNED_NOVEL_RULES>` from `novel_learned_rules.json` so GPT never starts as a "blank page".
4. **Learning Loop:** After `audit-novel` finds a repeatable flaw → add a crisp rule to `novel_learned_rules.json` + log `N-XX` in `NOVEL_PLAYBOOK_AND_BUG_LEDGER.md` + run `test_pipeline_backbone.py`.
