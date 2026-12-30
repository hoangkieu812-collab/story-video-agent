# Dedicated Custom Prompt — Row 10 / Sheet #9 (`story_449`: "That Fool Has No Idea" Phone Call + Stranger Enters Behind Wife)

Generic `DOOR_REVEAL + PHONE_CALL` caused `final_voice_mismatch` and plain/generic doorway newcomer visuals on this hook.

`openai_content.py` automatically loads these `video_rules` and `image_rules` whenever `row_index == 10` (or `sheet_number == 9`).

```video_rules
- [ROW_10_LIVING_ROOM_CONFRONTATION] STRICTLY 2 VISIBLE CHARACTERS AT FRAME 0 (`Daniel` husband + `Rachel` wife ONLY): Stage ALL 10 clips inside the bright upscale living room/entryway with the closed solid dark-wood front door centered behind them. `Rachel` holds her overnight bag in hand facing `Daniel` during `00.00–09.00s` as `Daniel` confronts her over the accidental open phone call (`"That fool has no idea..."`) while `Rachel` tries to deny or deflect (`Clear MALE voice` for Daniel, `Clear FEMALE voice` for Rachel; vary Beats 1–3 cleanly across all 10 scripts).
- [ROW_10_DOOR_REVEAL_AND_EYELINE] DOOR OPENING & HANDSOME NEWCOMER (`09.00–15.00s`): At `09.00–09.80s`, the solid dark-wood front door swings smoothly inward and stays wide open onto a warmly lit porch. Describe the arriving man with crisp video-safe attractiveness: `"a tall, handsome, charismatic 30-year-old man with chiseled features and crisp tailored attire steps cleanly into the warmly lit doorway behind Rachel"`. **LOOK-AT-DOOR-FIRST LOCK:** At `09.80–11.20s`, `Rachel` turns squarely toward the open doorway, her overnight bag slipping as she locks eyes directly on the man in shock (NEVER turning away before clearly seeing him!). Keep Beat 4 speaker/listener gender tags 100% explicit (`Clear FEMALE voice` if Rachel whispers `"What did you do?"` / `Clear MALE voice` if Daniel delivers the final twist; all non-speakers strictly silent with mouths closed), finishing by `14.0–14.3s`.
```

```image_rules
- [ROW_10_DANIEL_RACHEL_ONLY] STRICTLY TWO VISIBLE CHARACTERS AT FRAME 0 (`Daniel` and `Rachel` ONLY): `Daniel` (tall, broad-shouldered 30-year-old European man, 1.86m tall, crisp casual overshirt/sweater and dark trousers) stands calm and composed facing `Rachel` (strikingly beautiful 23-year-old European woman, slim hourglass model figure, 1.72m tall, glamorous tasteful PG-13 short outfit from pool, holding a stylish overnight bag in one hand). Between them in the rear middle ground is a 100% solid opaque heavy dark-wood front door (complete uncropped doorframe, ZERO glass panes, ZERO sidelights).
- [ROW_10_NO_NEWCOMER_IN_FRAME0] ABSOLUTELY DO NOT MENTION the arriving man, any third person, or anyone behind the door inside `IMAGE_PROMPTS_JSON`. Both mouths closed; nobody looks at the camera lens. Vary 10 distinct living-room entryway compositions across `"01"`..`"10"`.
```
