# Dedicated Custom Prompt — Row 30 / Sheet #34 (Packed Tampa Neon Bar + 6 DirA / 4 DirB Diverse Cliffhangers)

High-retention bar betrayal & trap-reveal hook: husband (`Ethan`) confronts wife (`Megan`) and male dancer (`Ryan`) in a packed downtown Tampa neon bar; at `09.00–10.50s` the solid dark-wood bar door opens revealing the surprise man who knows every secret.

`openai_content.py` automatically loads these `video_rules` and `image_rules` whenever `row_index == 30` (or `sheet_number == 34`).

```video_rules
- [ROW_30_6A_4B_DIVERSE_CLIFFHANGERS] EXACT 6 HƯỚNG A + 4 HƯỚNG B SPLIT WITH DIVERSE NATURAL CLOSING LINES (CRITICAL):
  - At `09.00–10.50s`, the solid dark-wood bar door swings smoothly inward into a warmly lit entrance and **a tall, handsome, charismatic 30-year-old man with chiseled features and crisp tailored style** steps cleanly into the open doorway (door stays wide open through `15.00s`). `Megan` and `Ethan` first turn and look squarely at him for `~1.5s`, then deliver the closing twist by `13.8–14.2s`:
  - **6 CLIPS — HƯỚNG A (`SCRIPT 01, 02, 04, 05, 06, 07`) — `Ethan → Megan` (ice-cold, merciless quiet triumph):**
    Vary the exact closing line naturally across these 6 clips (do NOT copy-paste the exact same sentence all 6 times; rotate crisp 7–9 word trap-reveal lines such as `"Say hello to the man who knows everything."`, `"I invited the only man who knows the truth."`, `"Go ahead—tell him what you just told me."`, `"Funny how quiet you get when he walks in."`, `"Looks like your two-year secret just arrived."`, `"You didn't think I walked in here alone?"`).
  - **4 CLIPS — HƯỚNG B (`SCRIPT 03, 08, 09, 10`) — `Megan → Ethan` (breathless, cracking dread):**
    Vary the exact closing line naturally across these 4 clips (do NOT copy-paste the exact same sentence all 4 times; rotate crisp 6–8 word panicked lines such as `"No... why did you bring him here?"`, `"Wait—how did you even find him?"`, `"Please... don't let him say a word."`, `"You called him here on purpose, didn't you?"`).
  - **3 `_intense` (`01, 02, 03`) + 7 Expressive Natural (`04`–`10`)**: Keep `Ethan` ice-cold and controlled (NEVER screaming); ZERO `"Hah!"` openers; ZERO phantom table/rail slams unless visibly within reach in Frame 0; in `00.00–06.00s`, the 4–6 deeply blurred bar patrons at the rear booths subtly turn their heads and exchange uneasy glances (NEVER frozen/still).
```

```image_rules
- [ROW_30_BAR_CROWD_AND_DOOR] PACKED TAMPA NEON BAR + 4–6 STAGGERED BOKEH PATRONS + SOLID DOOR:
  - Foreground: `Ethan` (husband) and `Megan` (wife) — include `Ryan` (male dancer with arm around Megan's waist) in 3-shot variants (`01, 02, 04, 05, 06, 08, 09`) and omit `Ryan` in tight 2-shot variants (`03, 07, 10`).
  - Frame a **100% solid opaque heavy dark-wood single-leaf bar entrance door** (zero glass panes, full uncropped doorframe) in the rear middle-ground. **NEVER mention the concealed newcomer** anywhere inside `IMAGE_PROMPTS_JSON`.
  - Background: **4–6 candidly seated or leaning adult bar patrons** scattered across deeper rear booths/barstools at staggered depths and varied three-quarter angles in **heavy creamy `85mm f/1.8` bokeh**, pausing casually with quiet curiosity — **STRICTLY NO hands covering mouths, NO open-mouthed gasps, and NO raised smartphones at Frame 0!**
  - Vary 10 distinct hairstyles/outfits for Megan (chic glamorous nightclub mini dresses/skirts — tasteful high-fashion allure, no backless/side cutouts, no nudity) and 10 distinct vibrant downtown Tampa bar interiors & neon lighting palettes.
```
