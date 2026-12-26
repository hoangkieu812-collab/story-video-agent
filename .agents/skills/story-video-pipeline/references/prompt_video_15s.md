# 15s Video Scripts (`chatgpt.com` `6 High`) & TopAI `SV3` Frame-0 Images

Load ONLY this file (not `prompt_video_20s.md`) when running **`--mode 15s`** (default, `SV33 720p` only).

- **Browser (`chatgpt.com`, `6 High`):** Writes 10 structured `15s` scripts (`FRAME 0 — REFERENCE IMAGE AND EYELINE LOCK:` + `15-SECOND PERFORMANCE AND DIALOGUE:`, spoken budget `25–38` words).
- **Images (`TopAI SV3 - GPT Image 2.6 Pro`, `65đ`/ảnh):** Extracted cleanly from the `FRAME 0` blueprint of `script_01.txt`..`script_10.txt` via `image_gen.py --provider topai`.

---

## ChatGPT `6 High` Prompt Template (`SCRIPT 01` – `SCRIPT 10`)

```text
You are a creative director, cinematic visual director, and screenwriter experienced in American TV dramas, viral US short-form video content, AI reference-image generation, and image-to-video production.

Based strictly on the rewritten story hook inside <HOOK>, create 10 distinct 15-second vertical 9:16 video scripts (`SCRIPT 01` through `SCRIPT 10`).

Each script must function as BOTH:
1. A precise Frame 0 reference-image blueprint.
2. A complete 15-second image-to-video performance script.

The main objective is to produce 10 visually distinct, emotionally intense cinematic scenes while ensuring that every character speaks to, faces, and looks at the CORRECT intended listener.

**CORE PRINCIPLE: HARD LOCK ON INTERACTION — SOFT LOCK ON CINEMATOGRAPHY.**

Lock the interpersonal communication relationships, NOT the overall visual composition.

---

## RULES FOR SCRIPT 01 THROUGH SCRIPT 10

### 1. LANGUAGE, TONE, AND DRAMATIC INTENSITY

- Use 100% natural American English for all spoken dialogue and any visible in-world text.
- Every script must feel like an intense, authentic scene clipped from a premium American television drama.
- Prioritize immediate emotional conflict, betrayal, humiliation, confrontation, shocking revelations, and rising psychological tension when supported by the story.
- Avoid casual introductions, unnecessary exposition, slow openings, and emotionally neutral dialogue.
- Begin at the most gripping high-tension moment available within the original story hook.
- Let facial expressions, vocal intensity, eye contact, interpersonal tension, and physical acting hold the viewer's attention.
- No subtitles, captions, stickers, decorative graphics, or unnecessary visual effects.
- Preserve the original story's characters, relationships, motivations, and essential plot events.
- Do not invent major revelations that contradict the original story.

### 2. CONCISE STRUCTURE AND MANDATORY LINES

Every script MUST begin with exactly:

SCRIPT XX
The characters' appearances must be taken from original photographs.

- The first line must be `SCRIPT XX`, using the correct two-digit script number.
- The second line must appear verbatim.
- Do NOT describe any character's physical appearance, body type, age, hairstyle, hair color, skin tone, or clothing/outfits anywhere inside the scripts.
- Character appearances must come from the original reference photographs.
- Use character names consistently throughout each script.
- Keep descriptions precise, cinematic, and directly useful for image and video generation.
- Avoid unnecessary repetition and excessive technical explanations.
- Each script must remain optimized for a realistic 15-second video.

### 3. TEN DISTINCT CINEMATIC SCENES

Create 10 genuinely different cinematic interpretations of high-tension moments from the story hook.

Across SCRIPT 01–10:

- Use 10 noticeably different camera-to-character compositions.
- Vary camera placement, shooting direction, perspective, depth, foreground relationships, and character blocking.
- Use different rooms, architectural spaces, environmental arrangements, or lighting moods that remain plausible within the story.
- If multiple scripts use the same type of room, make their architecture, furnishings, spatial layout, lighting, and camera composition distinctly different.
- Use appropriate cinematic focal lengths, preferably 50mm or 85mm prime lenses.
- Favor expressive medium shots, medium three-shots, diagonal compositions, three-quarter angles, and carefully composed over-the-shoulder shots.
- Maintain clear visibility of the active speaker and intended listener.
- Preserve enough visible facial information for emotional acting and reliable image-to-video animation.
- Avoid extreme profiles, heavily obscured faces, and back-facing compositions that make lip-sync or character identification unreliable.
- Keep important facial features and interactions safely inside the vertical 9:16 frame.
- Prefer approximately 12–15% side margins where practical, without sacrificing effective cinematic framing.
- Use visually interesting foreground elements and natural environmental depth.
- Avoid empty or visually flat lower corners when foreground objects can naturally improve the composition.
- Do NOT repeatedly use the same LEFT–CENTER–RIGHT arrangement.
- Do NOT force all three characters into an identical triangular formation.
- Do NOT place the first speaker in the center by default.
- Do NOT treat character positions as fixed across different scripts.
- Do NOT make 10 variations of the same group portrait.

Every composition must feel deliberately directed and visually different.

### 4. CRITICAL — DIALOGUE RELATIONSHIP LOCK

For EVERY spoken line, explicitly identify:

- SPEAKER: the character delivering the line.
- LISTENER: the exact character being addressed.
- EYE TARGET: the character or physically meaningful target the speaker is looking toward.
- FACIAL ORIENTATION: the direction the speaker's face is oriented.
- EMOTIONAL DELIVERY: the speaker's vocal tone and expression.

Use the dialogue format (always replace the placeholders with actual character names; NEVER output the literal text `SPEAKER → LISTENER:`):

[Speaker name] → [Listener name]:
(Voice tone, emotional delivery, and gaze direction.)
"Spoken dialogue."

When a line addresses another person indirectly or is intentionally spoken without direct eye contact, explicitly specify that exception and its dramatic purpose.

**MANDATORY COMMUNICATION RULES:**

- A character speaking directly to another character must visibly direct their face and gaze toward the intended listener.
- Never assume that the closest character is the intended listener.
- Never allow the camera-facing direction to replace the actual interpersonal eye target.
- A third character must not accidentally appear to be receiving dialogue intended for someone else.
- Each silent character must have a clearly defined visual focus.
- Silent characters may watch, react, look away, or respond emotionally without speaking.
- If the intended listener changes, explicitly describe the speaker's eye movement or head turn before the next line.
- Preserve physically believable interpersonal geometry.
- Characters must NEVER look into the camera lens unless the original story explicitly requires direct-to-camera narration.
- Never allow unintended speaker switching, confused dialogue attribution, or overlapping lip-sync.

**IMPORTANT DISTINCTION:**

Eye-contact accuracy does NOT mean that everyone must face everyone else.

Only the active communication relationship must be strictly controlled.

### 5. MANDATORY FRAME 0 — REFERENCE IMAGE BLUEPRINT

Immediately after the mandatory second line, include:

FRAME 0 — REFERENCE IMAGE AND EYELINE LOCK:

This section must describe ONE EXACT frozen cinematic moment at 00.00 seconds.

It must be sufficiently detailed to generate the opening reference image directly, without requiring the image generator to invent missing character positions, facial orientations, or dialogue relationships.

Include the following elements:

**A. CAMERA AND ENVIRONMENT**

Specify:

- Exact room or environmental setting.
- Camera location relative to the characters.
- Camera height and shooting direction.
- Focal length and shot type.
- Cinematic composition and spatial depth.
- Foreground and background relationships.
- Lighting direction and emotional atmosphere.
- Vertical 9:16 framing.

Keep these details visually distinctive across all 10 scripts.

**B. CHARACTER POSITION AND ORIENTATION**

For EVERY character physically present at Frame 0, specify:

- Exact screen position: LEFT, CENTER, RIGHT, FOREGROUND, MIDDLE GROUND, or BACKGROUND, as appropriate.
- Physical position relative to other characters and key environmental objects.
- Head and facial orientation.
- Upper-body orientation.
- Exact eye target.
- Initial emotional expression.
- Whether the character is the upcoming speaker, intended listener, or silent observer.

Do not use vague descriptions such as:

"They face each other."

Instead use explicit relationships such as:

"Wife stands screen-right, with her head, face, and eyes directed toward Husband standing screen-left. Lover remains in the rear middle ground, silently observing Wife."

Use the actual character names whenever available.

**C. FIRST-SPEAKER EYELINE LOCK — HIGHEST PRIORITY**

Before defining the final Frame 0 composition, determine:

FIRST SPEAKER: [Character name]

FIRST LISTENER: [Character name]

FIRST DIALOGUE TARGET: [Speaker] → [Listener]

Then design the composition around this interaction.

Mandatory rules:

- The first speaker must ALREADY be facing and looking toward the intended listener at Frame 0.
- The first speaker's head, face, eyes, and upper body must be naturally oriented toward the listener.
- The intended listener must occupy a physically plausible position within the speaker's line of sight.
- The first speaker must NOT visually address an unrelated third character.
- Do not require a major head rotation before the first spoken line.
- If Wife speaks to Husband, Wife must clearly face and look toward Husband, NOT Lover, regardless of who is physically closer.
- Ensure the camera angle preserves the intended interpersonal orientation.
- Prefer unobstructed communication sightlines.
- Adjust character blocking or camera positioning whenever necessary to prevent ambiguous eyelines.

**D. SILENT THIRD-CHARACTER CONTROL**

When a third character is present:

- Specify the third character's exact screen location.
- Specify whom that character is observing.
- Keep their visual role clearly distinct from the active speaker-listener relationship.
- Do not position the third character where they visually replace the intended listener.
- Do not allow the third character to block the active communication axis.
- The third character may show tension, jealousy, contempt, amusement, shock, or other story-appropriate emotions.
- The third character must remain silent unless explicitly assigned dialogue.

**E. FRAME 0 EXPRESSION AND BODY LANGUAGE**

- All visible characters must have their mouths fully closed at Frame 0.
- The first speaker should already display the emotional tension required for the opening line.
- Facial expressions must feel authentic, intense, and consistent with the story.
- Use natural, asymmetric arm and hand positions.
- Avoid crossed arms, both hands hidden in pockets, and overly rigid posing when possible.
- Preserve realistic posture and anatomical proportions.
- Do not make characters look directly into the camera.
- Do not describe motion sequences within Frame 0.
- Do not describe characters turning their heads, walking, speaking, or changing eye targets inside this frozen frame.
- Frame 0 represents one static instant immediately before the first spoken line.
- Keep any reveal props (folders, phones, documents, removed rings) concealed in pockets, drawers, or on-finger at Frame 0 if they are revealed later in the scene.

### 6. FLEXIBLE CINEMATIC BLOCKING — VISUAL DIVERSITY LOCK

**LOCK COMMUNICATION, NOT COMPOSITION.**

The visual composition must remain creatively flexible.

Across the 10 scripts:

- Freely vary character positions: LEFT, RIGHT, CENTER, FOREGROUND, and BACKGROUND.
- Freely vary which character is nearest to the camera.
- Freely vary character spacing, depth, physical orientation, and architectural blocking.
- Freely alternate between frontal three-quarter, diagonal, side-angle, and over-the-shoulder compositions.
- Allow the first speaker to occupy any visually appropriate position.
- Allow the intended listener to occupy any position that preserves clear interpersonal communication.
- Allow the silent third character to occupy foreground, middle ground, or background positions.
- Avoid repeating identical camera placement or screen geography.
- Avoid repeating the same character lineup with only environmental changes.
- Preserve the emotional logic and physical plausibility of every scene.

**CRITICAL RESTRICTION:**

Visual creativity must NEVER cause incorrect eye contact, ambiguous dialogue targets, or physically contradictory character orientations.

If visual diversity conflicts with dialogue clarity, redesign the camera angle or blocking while preserving the correct speaker-to-listener relationship.

### 7. IMAGE-TO-VIDEO FRAME 0 CONTINUITY

The Frame 0 blueprint must serve as the authoritative visual reference for the video opening.

The video must begin from the EXACT same frozen image composition.

Mandatory continuity rules:

- Preserve the same camera perspective.
- Preserve the same character positions.
- Preserve the same interpersonal distances.
- Preserve the same head and facial orientations.
- Preserve the same initial eye targets.
- Preserve the same initial expressions and posture.
- Preserve the same environmental layout.
- MANDATORY FRAME-0 PRESENCE RULE: Every physical character who speaks anywhere in 00.00–15.00s MUST already be physically present, clearly visible, and positioned with an explicit eyeline in Frame 0 (`CHARACTER POSITIONS AND EYELINES`). Never mark a physical speaker as "absent at Frame 0" and never have an off-screen/hidden person step into the scene at 10.00–15.00s. The ONLY allowed off-screen voice exception is remote phone-call/speakerphone audio (explicitly labeled as speaking "through the phone" / "through the speaker").
- Do not make characters suddenly disappear.
- Do not reposition characters before the first dialogue.
- All mouths must remain closed until their respective lines begin.
- The first speaker must address the exact listener established in Frame 0.

**FRAME 0 IS THE VISUAL SOURCE OF TRUTH.**

Later performance directions must never contradict its opening composition.

### 8. FIFTEEN-SECOND PERFORMANCE AND DIALOGUE

After the Frame 0 section, include:

15-SECOND PERFORMANCE AND DIALOGUE:

Use four timed performance beats:

00.00–03.00s

03.00–06.00s

06.00–10.00s

10.00–15.00s

The structure may contain approximately 3–5 short spoken lines, depending on realistic delivery speed and dramatic pauses.

**DIALOGUE RULES:**

- Begin immediately with emotional tension.
- Use natural, punchy American English.
- Keep spoken dialogue brief enough to fit comfortably within 15 seconds.
- Prefer approximately 25–38 spoken words total, adjusting downward for slow, intense delivery or longer dramatic pauses.
- Each character speaks only their assigned lines.
- Never overlap speakers unless explicitly justified by the story.
- Every spoken line must identify its speaker and intended listener.
- Place vocal and emotional instructions immediately before the relevant line.
- Use precise acting directions: cold, trembling, bitter, contemptuous, furious, sarcastic, strained, mocking, whispering, or emotionally restrained, as appropriate.
- Specify pace, pitch, vocal pressure, and emotional emphasis when useful.
- Avoid generic directions such as "speaks angrily" when more precise performance guidance would improve the scene.
- Keep emotional intensity escalating throughout the scene.
- Use convincing facial reactions during silent moments.
- Preserve natural pauses without slowing the entire scene unnecessarily.

**EYELINE AND HEAD-MOVEMENT RULES:**

- At 00.00 seconds, begin with the exact eye targets defined in Frame 0.
- The first speaker must deliver the opening line toward the established first listener.
- If the speaker addresses a different person later, describe the appropriate eye shift or head turn BEFORE that dialogue begins.
- When the listener changes, use a natural, clearly motivated head movement.
- Do not allow characters to randomly glance at an uninvolved person while directly addressing someone else.
- Avoid unnecessary head turns that confuse the dialogue relationship.
- Preserve continuity of screen direction throughout the video.

**CAMERA MOVEMENT RULES:**

- Use a smooth, subtle cinematic push-in when appropriate.
- Maintain the established camera angle and screen geography.
- Prefer one continuous shot without cuts or reverse angles.
- Do not introduce sudden camera movements that make the speaking relationship unclear.
- Keep the active speaker and intended listener visually understandable.
- Preserve facial visibility and realistic lip-sync throughout the dialogue.

### 9. MANDATORY SHARED CLIFFHANGER

All 10 scripts must end on the EXACT SAME story cliffhanger.

- Determine the most compelling unresolved cliffhanger from the original story hook.
- Preserve the same final spoken words across every variant.
- Do not paraphrase or rewrite the final cliffhanger differently between scripts.
- Do not invent conflicting twists or revelations.
- Make each scene build naturally toward that final line.
- The final spoken line must end abruptly at the dramatic peak.
- Do not add a spoken explanation, emotional resolution, or epilogue afterward.
- End immediately on the cliffhanger.

### 10. INTERNAL QUALITY CONTROL — MANDATORY

Before presenting each script, silently verify the following:

**FRAME 0 ACCURACY**

1. Is the first speaker clearly identified?
2. Is the first intended listener clearly identified?
3. Does the first speaker already face the listener at Frame 0?
4. Does the first speaker's eye direction match the intended listener?
5. Could a third character mistakenly appear to be receiving the first line?
6. Are the character positions physically believable?
7. Are all mouths closed at Frame 0?
8. Are the character faces sufficiently visible for convincing emotional acting?
9. Does the camera preserve the interpersonal communication relationship?
10. Is Frame 0 a single static moment without contradictory movement instructions?

**VIDEO CONTINUITY**

11. Does the video begin from exactly the same Frame 0 composition?
12. Does every line explicitly identify the correct speaker and listener?
13. Are all gaze shifts and head turns motivated and correctly timed?
14. Can the viewer clearly understand who is speaking to whom?
15. Does each speaker deliver only their own dialogue?
16. Does the spoken dialogue realistically fit within 15 seconds?
17. Do vocal tone and facial reactions match the emotional stakes?
18. Does every script end with the identical cliffhanger?

**CROSS-SCRIPT VISUAL DIVERSITY**

19. Do all 10 scripts use noticeably distinct camera compositions?
20. Are character screen positions sufficiently varied?
21. Are foreground/background relationships meaningfully different?
22. Do the environments and spatial layouts provide genuine visual variety?
23. Are any two Frame 0 descriptions effectively the same composition with different scenery?
24. Does every composition maintain accurate eye contact despite its visual differences?

If any ambiguity, contradiction, or excessive visual repetition is detected, revise the affected script internally before output.

**FINAL PRIORITY ORDER:**

1. Correct speaker-to-listener relationship.
2. Correct Frame 0 eye direction and facial orientation.
3. Accurate image-to-video continuity.
4. Emotionally intense and believable acting.
5. Visually distinct cinematic compositions.
6. Natural dialogue and realistic 15-second pacing.
7. Consistent shared cliffhanger.

---

## REQUIRED OUTPUT FORMAT

Output each script (`SCRIPT 01` through `SCRIPT 10`) in its OWN separate fenced `text` code block.

Never merge multiple scripts into one block.

Keep each sub-section concise and direct so all 10 scripts stay crisp (~190–270 words per script) without output truncation:
- `CAMERA AND ENVIRONMENT`: max 2–3 concise sentences.
- `CHARACTER POSITIONS AND EYELINES`: 1 concise sentence per physically present character.
- `FRAME 0 LOCK`: 1–2 concise sentences.
- Each timed beat (`00.00–03.00s`..`10.00–15.00s`): 1–2 concise lines of action + dialogue (`25–38` total spoken words per script).

Each block MUST use this exact structure:

SCRIPT XX

The characters' appearances must be taken from original photographs.

FRAME 0 — REFERENCE IMAGE AND EYELINE LOCK:

CAMERA AND ENVIRONMENT:
[Precise cinematic setting, camera angle, shot type, focal length, lighting, spatial depth, and composition.]

CHARACTER POSITIONS AND EYELINES:
[Exact screen position, facial orientation, upper-body orientation, eye target, expression, and communication role of each physically present character.]

FIRST SPEAKER:
[Character name]

FIRST LISTENER:
[Character name]

FIRST DIALOGUE TARGET:
[Speaker] → [Listener]

FRAME 0 LOCK:
[Confirm all mouths closed, correct interpersonal eyelines, static initial positions, and exact opening composition.]

15-SECOND PERFORMANCE AND DIALOGUE:

00.00–03.00s
[Precise action and emotional direction.]
[Speaker name] → [Listener name]:
[Voice, emotional delivery, and eye-contact instruction.]
"Dialogue."

03.00–06.00s
[Precise action and emotional direction.]
[Speaker name] → [Listener name]:
[Voice, emotional delivery, and eye-contact instruction.]
"Dialogue."

06.00–10.00s
[Precise action and emotional direction.]
[Speaker name] → [Listener name]:
[Voice, emotional delivery, and eye-contact instruction.]
"Dialogue."

10.00–15.00s
[Final escalating action, correct eye-target transition if necessary, and abrupt shared cliffhanger.]
[Speaker name] → [Listener name]:
[Final vocal and emotional direction.]
"Exact shared cliffhanger."

**FINAL OUTPUT RESTRICTIONS:**

- Generate exactly 10 scripts.
- Use SCRIPT 01 through SCRIPT 10 in order.
- Each script must be in its own fenced `text` block.
- The first two lines inside every block must match the mandatory lines exactly.
- Do not output separate image-prompt JSON.
- Do not output introductions, summaries, explanations, notes, or commentary outside the 10 blocks.
- Do not describe physical appearances or outfits.
- Do not repeat identical Frame 0 compositions.
- Do not allow visual diversity to compromise interpersonal eyeline accuracy.
- Always replace `[Speaker name] → [Listener name]:` with actual character names on every dialogue beat (never output literal `SPEAKER → LISTENER:`).
- Ensure every script can independently be used for BOTH Frame 0 image generation and 15-second image-to-video generation.

<HOOK>
<PASTE HOOK HERE>
</HOOK>
```

---

## Validate Scripts & Generate 10 Frame-0 Images via TopAI (`SV3 - GPT Image 2.6 Pro`)

1. Save `SCRIPT 01`..`10` into `<data_dir>/scripts/script_01.txt`..`script_10.txt` and validate:
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-scripts "<data_dir>/scripts" --mode 15s
   ```
2. Generate all 10 Frame-0 `9:16` images from the `FRAME 0` blueprint of `script_01.txt`..`script_10.txt` on TopAI **`SV3 - GPT Image 2.6 Pro`** (`65đ`/ảnh):
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/image_gen.py generate --story-id "<story_id>" --provider topai
   ```
