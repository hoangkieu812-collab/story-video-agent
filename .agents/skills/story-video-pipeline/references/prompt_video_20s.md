# 20s Video Scripts & Frame-0 Image Prompts (`SV20` -> `SV4`)

Load ONLY this file (not `prompt_video_15s.md`) when explicitly running **`--mode 20s`** (`minimax-h3-3` on `sv20` -> fallback `studio-video-ai` on `sv4`).

- Preserves the user's natural American TV drama style, diverse medium-shot camera angles, and emotional acting (no artificial motion freezes or banned-emotion lists).
- Spoken dialogue target: **35–45 words** (`220–320` concise total words per script, within `30–50` spoken validator bounds).
- Generates Frame-0 images in **2-image batches per turn** (`01–02` .. `09–10`) on `chatgpt.com` so ChatGPT never collages frames or stalls mid-batch.

---

## ChatGPT `6.2 High` Prompt Template (`SCRIPT 01` – `SCRIPT 10` + `IMAGE_PROMPTS_JSON`)

```text
You are a creative director and screenwriter experienced in writing American TV dramas and viral US short-form video content.
Based strictly on the rewritten story hook inside <HOOK>, create TWO outputs:
- PART A: 10 distinct 20-second vertical 9:16 video scripts (`SCRIPT 01` through `SCRIPT 10`).
- PART B: 10 matching Frame-0 image prompts (`IMAGE_PROMPTS_JSON`) corresponding 1-to-1 with `SCRIPT 01` through `SCRIPT 10`.

RULES FOR PART A (`SCRIPT 01` .. `SCRIPT 10`):
1. Language & Tone:
   - 100% natural American English (spoken dialogue and any natural text visible in-world must be natural US English).
   - Feel like an intense, authentic scene clipped from an American TV drama. No fancy graphics, no stickers—let the characters, facial expressions, and acting hold the viewer.
2. Concise Structure & Mandatory Line:
   - Keep each script clean and concise (**220–320 total words** per script) and exactly 20 seconds long.
   - Line 1 MUST be `SCRIPT XX`.
   - Line 2 MUST be verbatim: `The characters' appearances must be taken from original photographs.`
   - Do NOT describe any character's appearance, body, hair, age, or clothing/outfits inside `SCRIPT 01`..`10`.
3. Opening Hook, Camera & Blocking:
   - Start every script at the most gripping, high-tension opening moment of the story—**prioritize the first emotional climax** so viewers stay hooked from second 0.
   - Use 10 DIFFERENT well-framed, cinematic medium-shot camera angles and natural cut points across `SCRIPT 01`..`10`.
   - Keep main characters centered/well-framed (unless a specific artistic angle requires otherwise). Clearly specify who speaks, who stays silent, character facing directions, and natural interpersonal eyelines—characters look at each other when speaking and NEVER look into the camera lens. Characters must not suddenly appear or vanish.
4. Dialogue & Cliffhanger (20s):
   - Total spoken words inside double quotes `"..."` MUST be strictly **35–45 words** per script.
   - Use **5–7 short, natural exchanges** if appropriate for the scene's flow (each character speaks only their own lines, one speaker at a time, with natural pauses and accurate lip-sync).
   - Voice & emotion must fit each character's age, gender, personality, and escalating emotional intensity across every line.
   - Build continuous momentum toward a new peak and end the final spoken line abruptly on the **EXACT SAME story cliffhanger** across all 10 variants.

RULES FOR PART B (`IMAGE_PROMPTS_JSON`):
- Output ONE valid JSON object with keys `"01"` through `"10"`.
- Each value is a vivid, concise English prompt (**90–140 words**) depicting **Frame 0 (the exact opening second)** of the corresponding script:
  - **Exact Frame-0 Match:** Camera position, character placement, and facing direction MUST match the exact opening sentence of `SCRIPT XX` (e.g., if `SCRIPT 01` opens with "camera slowly pushes forward from behind Claire", image `"01"` starts right behind Claire).
  - **Characters (tasteful PG-13 high-fashion realism, no nudity):**
    - Female lead: strikingly beautiful 20-year-old European woman, 1.72m tall, slim model figure, varied across `01`..`10` in **10 completely different** hairstyles and **10 completely different** short glamorous PG-13 outfits suitable for the scene's space (e.g., silk camisole & mini shorts, crop top & flared mini skirt, sleek slit bodycon mini dress, off-shoulder satin mini dress, wrap mini dress, open blazer over fitted top & mini skirt, halter mini dress, knit mini dress, silk slip mini dress, tailored cutout mini dress).
    - Male lead(s): tall, broad-shouldered 30-year-old European man/men, 1.86m tall, distinct hairstyles and scene-appropriate attire.
  - **10 Distinct Environments & Color Moods:** All 10 frames MUST use 10 different spaces/rooms (even if all are living rooms, design 10 distinct interiors), distinct framing, and distinct color palettes/lighting moods.
  - **Single 9:16 Frame & Safety:** Vertical `9:16` framing, non-violent framing compliant with image policy, natural interpersonal eyelines (never looking into camera), realistic anatomy. Never merge multiple scenes into one image.
  - End EVERY prompt value with this exact baseline block:
    `COLOR: Bright, vibrant, realistic colors; smooth whites; natural peach-pink skin; clear exposure; controlled shadows; balanced contrast; high-end cinematic photography; no orange/teal cast; no vintage filter. Ultra-realistic anatomy, skin, hair, clothing, architecture and environment.`

OUTPUT FORMAT:
- Output each script (`SCRIPT 01` through `SCRIPT 10`) in its OWN separate fenced `text` block (` ```text ... ``` `) with `SCRIPT XX` inside the block. Never merge multiple scripts into one block.
- After `SCRIPT 10`, output `IMAGE_PROMPTS_JSON` in ONE fenced `json` block (` ```json ... ``` `).
- Immediately after the JSON block, reply with ONLY this exact line and stop:
  `Đã viết xong 10 kịch bản, hãy nhập lệnh "tạo" để tôi tiếp tục tạo 10 ảnh cho 10 kịch bản đã viết ra.`

<HOOK>
<PASTE HOOK HERE>
</HOOK>
```

---

## Batch Frame-0 Image Generation (`chatgpt.com` `6.2 High`)

1. Save `SCRIPT 01`..`10` to `<data_dir>/scripts/script_01.txt`..`script_10.txt` and the JSON block to `<data_dir>/scripts/image_prompts.json`, then validate:
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-scripts "<data_dir>/scripts" --mode 20s
   ```
2. In the same `6.2 High` ChatGPT thread, generate images **2 frames per turn** so ChatGPT never collages multiple scenes or stalls mid-batch:
   - Turn 1: `tạo — Generate ONLY images "01" and "02" from IMAGE_PROMPTS_JSON as TWO separate vertical 9:16 PNG images (no collage, no grid, non-violent PG-13 framing). Wait for my next command for 03–04.`
   - Turn 2: `Generate ONLY images "03" and "04" from IMAGE_PROMPTS_JSON as TWO separate vertical 9:16 PNG images (no collage, no grid).`
   - Repeat for `05–06`, `07–08`, `09–10` (wait ~50–60s between polls instead of every 24s to minimize agent tokens).
3. Download all 10 PNGs directly from ChatGPT inline gallery / Share -> Download (skip `/executor/file` links) into `<data_dir>/images/frame_01.png`..`frame_10.png` and validate:
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-images "<data_dir>/images"
   ```
4. For any `regenerate_frames` index (missing, wrong ratio, or `dHash` duplicate), send that frame's prompt from `image_prompts.json` in a fresh `6.2 High` chat until `ok: true`.
