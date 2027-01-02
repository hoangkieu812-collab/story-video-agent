# Shared Story Prompts (Hook Rewrite & Full Novel)

Shared across both `20s` and `15s` video modes.

---

## Stage 1: Rewrite Hook (650–750 words — `6 High` on `chatgpt.com`)

Paste this prompt on `chatgpt.com` (`6 High`) with the raw story inside `<ORIGINAL_STORY>`. Extract the single fenced `text` block directly into `<data_dir>/hook.txt`:

```text
Rewrite the story inside <ORIGINAL_STORY> in natural US English to be captivating and emotionally gripping, pausing right at the climax while preserving the original plot, character names, and key details.

Requirements:
- Length: strictly 660–710 words for the story body (excluding the final CTA lines, so total length stays around 685–735 words).
- Opening: revise the opening lines into an irresistible, high-curiosity hook that immediately pulls readers in.
- Do NOT invent a disembodied hand, wrist, watch, or cuff link poking around a distant doorway at the climax when the original hook does not contain it (AI video distorts floating hands/tiny props at doorways; keep the reveal either as a full doorway entrance or a clear foreground clue).
- Style: focus on intense, sharp dialogue and fast emotional escalation.
- Formatting: EVERY paragraph must contain strictly ONE sentence (or one line of dialogue), separated by a blank line. Never put two sentences in the same paragraph.
- Ending: at the end of the hook inside the same block, append EXACTLY ONE of these lines:
  ❣️✨❣️ See the full story at the link below. 👇👇👇
  💗🌹💗 Read more at this link. 👇👇👇
  ✨❤️✨ The rest awaits you at the link below. 👇🔗👇
  🌸❣️🌸 Read the next part below. 👇👇👇
  💕✨💕 Want to see the full story? Click below. 👇👇👇
  ❤️‍🩹🌷❤️‍🩹 The story continues here. 👇🔗👇
  🌹💫🌹 Discover the rest below. 👇👇👇
  ❣️💖❣️ Read more via this link. 👇✨👇
  💗✨🌸 The conclusion awaits you below. 👇👇👇
  🌷❤️🌷 Continue following the story via this link. 👇🔗👇
- Then add on the final line:
  Part 2 is in the first c0mment below—tap “View all c0mments” if you don’t see it. 👇

Output rule:
- Output ONLY ONE fenced `text` code block (` ```text ... ``` `) containing the entire rewritten hook and CTA.
- Do NOT write any intro, word count, note, or explanation outside the code block.

<ORIGINAL_STORY>
<PASTE OPENING TEXT HERE>
</ORIGINAL_STORY>
```

---

## Stage 3: Full Novel [LEGACY — CHỈ THAM KHẢO WEB CHATGPT]

> **Production Note (Updated 2027-01-02):** Production novel generation no longer uses this manual `chatgpt.com` prompt. It runs automatically via `scripts/openai_content.py` (`gpt-6.3-astra`, `2,150w/ch`, Hook Payoff in Ch 1, 0 fake-outs, runtime `<LEARNED_NOVEL_RULES>` from [`novel_learned_rules.json`](./novel_learned_rules.json)). See [`NOVEL_PLAYBOOK_AND_BUG_LEDGER.md`](./NOVEL_PLAYBOOK_AND_BUG_LEDGER.md) as the Single Source of Truth.

To avoid ChatGPT single-message output truncation (which shrinks chapters below 2,000 words or breaks Copy Code blocks), generate **2 chapters per turn** in the same `Instant` chat thread (split across Subagent B for Turn 1–2 and Subagent C resuming `/c/<chat_id>` for Turn 3+ to limit context growth), saving each turn cleanly into `<data_dir>/chapters/chapter_01_02.txt`, `chapter_03_04.txt`, ... until `THE END`, then run `pipeline_manager.py assemble-story --story-id "<story_id>"`.

### Turn 1 (Internal Blueprint + Chapters 1 & 2)

```text
Write a complete, emotionally gripping American English novel based on the story inside <HOOK>. Keep all original characters, core plot points, and setting consistent.

STEP 1 (Internal only — DO NOT output):
Plan a Novel Blueprint with:
- A compelling, high-curiosity main title in English.
- 6 to 9 chapters total, pacing a slow-burn romance, escalating conflict, rich emotional dialogue, delayed twist reveal, and a satisfying resolution in the final chapter.

STEP 2 (Write Chapters 1 and 2 ONLY in this response):
- Each chapter MUST be 2,000–2,500 words (never summarize or rush).
- Use natural US English, short readable paragraphs, vivid dialogue, and end each chapter on an emotional hook or cliffhanger.

STRICT OUTPUT FORMAT:
- Line 1 (outside the code block): `# **YOUR UPPERCASE ENGLISH TITLE**`
- Below the title, open ONE `text` code block (` ```text `) containing ONLY CHAPTER 1 and CHAPTER 2.
- Chapter headers MUST be on a single line, ALL CAPS, Arabic numerals, NO `#`, NO `*`, NO space after the colon:
  CHAPTER 1:THE SILVER GOWN
  CHAPTER 2:THE HIDDEN SECRET
- Do NOT write `CHAPTER ONE`, `CHAPTER TWO`, Blueprint, word counts, intro, or outro. End right after Chapter 2 inside the block.

<HOOK>
<PASTE REWRITTEN HOOK HERE>
</HOOK>
```

### Turn 2+ (Repeat until `THE END` in Chapter 6–9)

```text
Continue the novel seamlessly following your internal Blueprint.
Write the NEXT TWO chapters ONLY in one `text` code block (` ```text ... ``` `), strictly 2,000–2,500 words per chapter, using the exact `CHAPTER N:ALL CAPS TITLE` header format (no `#`, no `*`, Arabic numerals).
If this batch includes the final chapter (between Chapter 6 and Chapter 9), resolve all plot threads satisfyingly and end the final line with `THE END`.
Do not write any intro, summary, or text outside the code block.
```

**Export format rule:** `pipeline_manager.py assemble-story --story-id "<story_id>"` automatically joins `<data_dir>/chapters/chapter_*.txt`, extracts the uppercase `<TITLE>`, and writes `<TITLE>.txt` (title on line 1, blank line, then `CHAPTER 1:...` through `THE END`).

*(Optional Cover Image — only when explicitly requested by the user: generate 1 vertical `9:16` photorealistic American TV drama key visual focusing on the main characters and dramatic tension, no cartoon/anime, no text/title/watermark, high-res PNG.)*
