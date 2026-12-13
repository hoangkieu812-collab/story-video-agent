# DOCX Content & Prompt Specification

This reference preserves the exact content-generation rules from the user's DOCX specification.

---

## Stage 1: Rewrite Hook (650–750 words)

- Rewrite the opening story content in US English to be captivating and engaging, pausing right at the climax while preserving the original plot and details.
- Target length: **650–750 words**.
- Focus on intense, gripping dialogue between the characters.
- Revise the opening lines to create a strong hook that compels readers to click and keep reading.
- Use **short paragraphs** (each consisting of **just one sentence**).
- End with one of the following CTA lines (plus optional Part 2 comment line):
  - `❣️✨❣️ See the full story at the link below. 👇👇👇`
  - `💗🌹💗 Read more at this link. 👇👇👇`
  - `✨❤️✨ The rest awaits you at the link below. 👇🔗👇`
  - `🌸❣️🌸 Read the next part below. 👇👇👇`
  - `💕✨💕 Want to see the full story? Click below. 👇👇👇`
  - `❤️‍🩹🌷❤️‍🩹 The story continues here. 👇🔗👇`
  - `🌹💫🌹 Discover the rest below. 👇👇👇`
  - `❣️💖❣️ Read more via this link. 👇✨👇`
  - `💗✨🌸 The conclusion awaits you below. 👇👇👇`
  - `🌷❤️🌷 Continue following the story via this link. 👇🔗👇`
  - Optional follow-up: `Part 2 is in the first c0mment below—tap “View all c0mments” if you don’t see it. 👇`

---

## Stage 2: 10 Video Scripts (9:16, 20s) + 10 Frame-0 Images

### Video Script Rules (`SCRIPT 01` – `SCRIPT 10`)
Create **10 distinct 20-second 9:16 video scripts**, each with different medium-shot cinematic camera angles, all faithful to the rewritten hook:
- Language: Natural American English (both dialogue and any on-screen text).
- Vibe: Scene excerpt from an American TV drama.
- No fancy graphics, no stickers — rely on characters, facial expressions, and acting to retain viewers.
- Clearly specify **who speaks** and **who stays silent**; characters look naturally at each other while talking, **NEVER looking into the camera**; main characters centered (except special angles).
- **Spoken word count: strictly 35–45 spoken words** per script.
- **5–7 short exchanges** if natural to the scene.
- Each character speaks only their own lines; emotional intensity escalates with each line.
- Natural American English voice matching age, gender, personality, and emotion; natural pauses and accurate lip-sync.
- Diverse cinematic camera angles and natural cut points; characters must not suddenly appear or vanish.
- Build continuously toward a climax; end abruptly on the final line as a cliffhanger.
- **All 10 variants MUST end on the SAME story cliffhanger.**
- **Do NOT describe character appearances, clothing, or outfits inside the video script prompt.**
- **MUST include the line:** `Ngoại hình các nhân vật phải lấy từ ảnh gốc` (or keep this exact phrase in the video prompt header/body as required by the prompt spec).
- Start each script with the most gripping opening moment (prioritize the first peak climax).
- Store each `SCRIPT XX` separately (in `scripts/script_01.txt` .. `script_10.txt`, and if outputting for user review, 1 script per copy block with title inside the block).

### Frame-0 Image Rules (`frame_01.png` – `frame_10.png`)
Generate **10 separate 9:16 images** (never 10 panels in one image) representing **Frame 0 (the very first second)** of each of the 10 scripts:
- **Exact Frame-0 match:** If Script 1 opens with `"camera slowly pushes forward from behind Claire"`, `frame_01.png` MUST start directly behind Claire.
- **Female lead:** Beautiful European woman, 20 years old, slim model figure, 1m72, wearing setting-appropriate outfits randomly chosen from: short skirt, shorts & camisole (`áo 2 dây`), flared mini skirt (`váy xòe ngắn`), short dress, pretty short outfit, or slit bodycon dress (`đầm bodycon xẻ`), etc.
- **Male lead:** Tall, muscular European man, 30 years old, 1m86.
- **Uniqueness across all 10 scripts:** Character appearance, outfits, spatial environments (e.g., 10 completely different living rooms), and color palettes MUST all differ across `01..10`.
- **Mandatory color & realism block:**
  `COLOR: Bright, vibrant, realistic colors; smooth whites; natural peach-pink skin; clear exposure; controlled shadows; balanced contrast; high-end cinematic photography; no orange/teal cast; no vintage filter. Ultra-realistic anatomy, skin, hair, clothing, architecture and environment.`
- Choose non-violent framing for Frame 0 to avoid image-generation policy blocks.

---

## Stage 3: Full Novel (6–9 Chapters, 2,000–2,500 words/chapter)

1. **Foundation:** Use the rewritten hook as the starting foundation, keeping characters, main plot points, and initial setting consistent.
2. **Silent Novel Blueprint:** Plan a captivating English title and 6–9 chapter outlines (chapter title, brief summary, psychological arc, key twists) internally—**do NOT output or display the Blueprint**.
3. **Chapter Writing Rules:**
   - Write **6–9 chapters**, each **2,000–2,500 words** (never summarize or cut short).
   - Keep characterization consistent; don't reveal the main twist too early; build slow-burn tension and emotional depth; use crisp, emotional US English dialogue; use short, readable paragraphs.
   - End every chapter (except the last) with a cliffhanger or emotional beat; resolve all threads satisfyingly in the final chapter.
4. **Exact Formatting Rules:**
   - Main title: English, UPPERCASE, bold H1 (`# **TITLE**`) **outside** the Copy Code block.
   - All chapters in **ONE single** Copy Code block (for CMS paste, use `full_story.txt`).
   - Chapter headings: single line, ALL CAPS, Arabic numerals, **NO `*`, `#`, or Markdown characters**:
     - Correct: `CHAPTER 1:THE SILVER GOWN`
     - Wrong: `**CHAPTER ONE: THE SILVER GOWN**`, `# CHAPTER 1: ...`
   - End the final chapter with: `THE END`

---

## Stage 4: Story Cover Image (Optional / On Request)

- 1 vertical **9:16** cinematic PNG image capturing the main characters and most dramatic conflict.
- Realistic American TV drama still; natural expressive faces; no anime/cartoon/illustration; no text, title, logo, watermark, or stickers.
