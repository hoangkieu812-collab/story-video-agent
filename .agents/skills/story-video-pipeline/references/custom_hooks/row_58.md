# Dedicated Custom Prompt — Row 58 / Sheet #69 (`Hybrid Flexible: Covert Backyard Eavesdrop OR Direct Bedroom Confrontation`)

This hook contains TWO equally strong dramatic peaks: (A) eavesdropping from behind the kitchen door as the wife mocks her husband to friends on the backyard patio (like `story_428`), and (B) the upstairs bedroom doorway confrontation where the wife sees the open envelope & phone in her husband's hand and turns pale with fear (like `story_254`, `story_729`, `story_835`).

Instead of forcing all 10 scripts into one rigid mode, this custom prompt allows **per-script flexible mode selection** while tagging each script's `SCENE ANCHOR` cleanly so downstream `image_gen.py`, `topai_api.py`, and `audio_bgm.py` automatically apply the exact right camera guard, `_intense` flag, and BGM mix for EACH individual clip!

`openai_content.py` automatically loads these `video_rules` and `image_rules` whenever `row_index == 58` (or `sheet_number == 69`).

```video_rules
- [ROW_58_FLEXIBLE_MODE_ROUTING] PER-SCRIPT FLEXIBLE COVERT vs DIRECT SELECTION: Across `SCRIPT 01`..`SCRIPT 10`, freely choose for each script EITHER **Mode A (Covert Backyard Eavesdrop)** OR **Mode B (Direct Bedroom Confrontation)** (you may mix both modes across the 10 scripts, e.g., `01–03` Direct Confrontation for punchy `_intense` drama and `04–10` split naturally between Covert Backyard Eavesdrop and Direct Bedroom Confrontation):
  - **Whenever a script chooses Mode A (Covert Backyard Eavesdrop):**
    - Explicitly include the words `"blurred back-of-head silhouette in the lower foreground"` and `"unaware"` inside `SCENE ANCHOR` (this signals downstream `image_gen.py`, `topai_api.py`, and `audio_bgm.py` to auto-apply telephoto covert framing, skip `_intense`, and use whisper-safe `0.11` BGM for that exact clip!).
    - Lock static telephoto `120–135mm` camera from `00.00–09.50s` (`0` cuts!), unaware wife + friend rotated `70–85°` face-to-face across left-right axis never glancing toward the kitchen doorway; at `09.50s` execute ONE smooth rack-focus hold onto the foreground husband turning slightly into dim 3/4 profile with an **ultra-quiet, barely audible breathy MALE whisper** (`50%` lower volume, zero full-voice projection).
  - **Whenever a script chooses Mode B (Direct Bedroom Confrontation):**
    - Do NOT use `"silhouette"`, `"hiding behind"`, or `"eavesdrop"` in `SCENE ANCHOR` (this signals downstream tools to keep normal face-to-face framing, full `0.21–0.22` BGM, and calibrated `_intense` on `01–03`!).
    - Stage husband seated/standing calmly in the upstairs bedroom holding his smartphone beside the open envelope, facing his wife stopped in the bedroom doorway; wife's smug confidence breaks immediately into pale fear when she sees the envelope and phone; allow natural `0–2` motivated cuts.
```

```image_rules
- [ROW_58_SYNC_MODE_FRAMING] 1:1 MODE-SYNCED FRAME-0 COMPOSITION:
  - For every clip `"XX"` whose `SCRIPT XX` is **Mode A (Covert Backyard Eavesdrop)**: use `120–135mm f/1.8` telephoto voyeur framing — tuck the hiding husband into ONLY `14–18%` of a lower foreground corner behind the dark blurred kitchen doorway as a pure dark heavily blurred back-of-head and one-shoulder silhouette (`0%` face/jaw visible, hands out of view), framing the unaware wife and her female friend razor-sharp at `28–36%` height on the string-lit backyard patio rotated `70–85°` face-to-face (plus `4–6` blurred rear party guests in bokeh).
  - For every clip `"XX"` whose `SCRIPT XX` is **Mode B (Direct Bedroom Confrontation)**: use normal `50–85mm` dramatic two-shot framing inside the warmly lit upstairs master bedroom — husband seated on the bed edge or standing beside the open envelope holding a matte-black smartphone, facing his wife standing clearly inside the open bedroom doorway; both mouths closed, natural interpersonal eyelines (zero silhouette, zero covert corner framing).
```
