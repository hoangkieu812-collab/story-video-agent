# Dedicated Custom Prompt — Row 84 / Sheet #99 (`story_332`: 2 A.M. Locked-Out Wife + Dining Table Reveal)

Generic `DOOR_REVEAL` caused 3 physical contradictions on this hook:
1. Frame-0 tried to show BOTH Emily outside looking through a window AND Daniel inside beside a 100% solid opaque closed door with zero windows — geometrically impossible in one shot (producing open doors at Frame 0 or duplicate Emilys at window + door).
2. Both Daniel (releasing interior latch) and Emily (pushing door open with a broken key) acted on the same door simultaneously, breaking motion at 8–9s.
3. Describing Emily outside a solid closed door caused premature ghost appearances.

`openai_content.py` automatically loads the `video_rules` and `image_rules` blocks below whenever `row_index == 84` (or `sheet_number == 99`).

```video_rules
- [ROW_84_SINGLE_SIDE_INTERIOR] STRICT INTERIOR SINGLE-TAKE STAGING (NO DUAL-SIDE WINDOW IMPOSSIBILITY): Keep the camera strictly INSIDE the dimly lit suburban Ohio front entry hall throughout all 15 seconds. At `00.00s`, ONLY `Daniel` is physically visible inside the entry hall near the closed solid front door, with the lit dining room table (holding a plain brown envelope beside a small revealed object) clearly visible in the interior background behind him.
- [ROW_84_CONCEALED_EMILY_0_TO_9S] `Emily` is locked OUTSIDE behind the closed solid front door during `00.00–09.00s` (her key no longer works). Format Emily's lines during `00.00–09.00s` as `(Clear FEMALE voice; muffled through the closed front door; Daniel listens silently, mouth closed)`. Keep Emily 100% unseen until Daniel opens the door.
- [ROW_84_HUSBAND_ONLY_OPENS_DOOR] SINGLE-ACTOR DOOR OPENING (`09.00–10.50s`): At `09.00–10.50s`, **ONLY Daniel** reaches calmly to the interior deadbolt/handle and pulls the solid front door smoothly inward to open it wide (NEVER have Emily pushing the door or both characters touching the door simultaneously). Once the door is open, `Emily` steps clearly onto the threshold looking past Daniel toward the dining table, and the door stays wide open through `15.00s`.
- [ROW_84_SUBTLE_BEAT4] RESTRAINED CINEMATIC BEAT 4 (`10.50–15.00s`): Emily freezes on the threshold as her eyes lock onto the dining table behind Daniel, then glances back to Daniel's face with quiet dread (natural shoulder axis, NO exaggerated wide head-twist or camera-lens stare) to deliver the shared cliffhanger cleanly by `14.0–14.3s`, followed by silent eye-contact hold through `15.00s`.
- [ROW_84_VARIED_DIALOGUES] All 10 scripts (`SCRIPT 01`–`SCRIPT 10`) MUST use genuinely distinct Beats 1–3 dialogues covering Daniel's three months of quiet observation, her "business suite with her boss" lie, and the changed 2 A.M. lock before converging on the exact same Beat 4 cliffhanger. Never open any line with `"Daniel,"` or `"Emily,"`.
```

```image_rules
- [ROW_84_INTERIOR_ONLY_FRAME0] STRICTLY ONE VISIBLE CHARACTER AT FRAME 0 (`Daniel` ONLY): Frame the interior of the suburban Ohio front entry hall with `Daniel` (tall, broad-shouldered 30-year-old European man, 1.86m tall, dark hair, wearing a crisp casual overshirt or sweater and dark trousers) standing calmly inside near the closed solid dark-wood front door, facing toward the closed door with mouth strictly closed (never looking at the camera lens).
- [ROW_84_NO_EMILY_IN_IMAGE_PROMPT] ABSOLUTELY DO NOT MENTION `Emily`, her age, her dress, her key, or anyone outside/behind the door anywhere inside `IMAGE_PROMPTS_JSON` (omitting her completely guarantees the door stays 100% closed and prevents ghost/duplicate characters).
- [ROW_84_SOLID_DOOR_AND_TABLE] Keep the front door 100% solid opaque heavy dark wood (ZERO glass panes, ZERO sidelights, ZERO side windows) with its complete doorframe uncropped in the frame. In the warmly lit interior background behind Daniel, show the edge of the dining table holding a plain sealed brown envelope (no readable text).
- [ROW_84_10_ANGLES] Vary camera height, framing (`50mm`/`85mm` medium & medium-wide), lighting contrast (moonlit hall vs warm dining-room lamp), and Daniel's left/right placement across `"01"`..`"10"` while always keeping Daniel clearly facing the closed door with the dining table subtly visible behind him.
```
