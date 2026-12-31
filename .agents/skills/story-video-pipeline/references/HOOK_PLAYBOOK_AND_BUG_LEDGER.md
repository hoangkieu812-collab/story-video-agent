# Story-Video Pipeline — Permanent Knowledge Backbone, Tag Decision Matrix & Bug Ledger

> **SINGLE SOURCE OF TRUTH (NEVER FORGET).**
> Read this document BEFORE classifying any new hook, editing prompt templates, adding `custom_hooks/row_*.md`, or running a production batch.
> Machine-enforced companion tools:
> - Classifier & Sheet Auditor: `scripts/hook_classifier.py`
> - Pre-Gen Validators: `scripts/validators.py`
> - Automated Regression Tests: `scripts/test_pipeline_backbone.py`

---

## 1. The 10 Error-Risk Hook Archetypes (Classify Every New Hook Here First)

| # | Archetype | Typical Hook Pattern | Primary Failure Modes on SV3 / Muse Video 2 | Required Tags & Prevention Rule |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Public Party / Bar / Banquet Confrontation** | Wife humiliates husband in front of coworkers/guests (`#34`, `#161`, `#211`, `#127`) | Wax-statue frozen crowd (`8–15` sharp guests), hands covering mouths / raised phones at Frame 0, all 3 people screaming at once, phantom table slams, smug Beat 2 after hard legal proof | `STANDARD` (+ `SENIOR` if elderly lawyer/parent). Apply **Anti-Wax-Statue Crowd** (`4–6` staggered adults in `85mm f/1.8` bokeh, zero hands-over-mouth/phones at Frame 0, 1 prop-free micro-action in `0–6s`), **3 `_intense` (`01–03`, max 1 raised beat, zero `"Hah!"`) + 7 Expressive Natural**, **Evidence-Driven Beat-2 Breakdown**. |
| **2** | **Surprise Doorway Arrival** | Closed door opens at Beat 4 revealing lover / lawyer / rival / secret witness (`#34`, `#86`, `#148`) | Glass door spoils newcomer at `0.0s`, cropped doorframe morphs, ghost hand-through-door, plain/ugly newcomer, turning away before looking at door, open-door knocking SFX | `DOOR_REVEAL` (ONLY when closed door opens at climax — NOT when door is already open at Frame 0 like `#167`!). Max 2 Frame-0 leads (+1 entering = 3), 100% solid opaque uncropped door, omit concealed newcomer from `IMAGE_PROMPTS_JSON`, glamorous video-safe newcomer cue in `SCRIPT`, `LOOK-AT-DOOR-FIRST`. |
| **3** | **Covert Eavesdrop / Spying** | Husband/wife hides behind door/wall/glass door listening to secret confession or call (`#28`, `#85`, `#220`, `#228`) | Observer steals lip-sync (`>0%` jaw visible), observer duplicated (`2` men), unaware target glances toward doorway/camera, whisper too loud (`Close-mic baritone`), `_intense` / loud BGM ruins stealth | `COVERT_PA2` (if observer speaks/whispers/reacts at `09.5–15s`) OR `COVERT_PA1` (0 observer lines). **ONLY attach when the 15s climax itself is covert eavesdropping — NEVER when eavesdropping was only backstory (`#86`, `#148`)!** Forces `0` cuts, `bgm_vol=0.11`, skips `_intense`, `120–135mm f/1.8` pure back-of-head corner silhouette (`14–18%`). |
| **4** | **Remote Phone Call / Voicemail** | Spouses separated (e.g. Miami rooftop vs home office, `#84`, `#161`) | **1-person lone man in empty room holding phone** kills 0–3s scroll-stop & CTR; or phone raises late after audio starts | `PHONE_CALL`. **NO 1-PERSON SOLO PHONE-CALL LOCK** (exempt `COVERT_PA1/PA2` spying scenes): either **(A) Flip camera to glamorous female-lead end of call** (`#84`: Vanessa on Miami rooftop holding envelope + 4 blurred guests) OR **(B) Stage the hook's explosive in-person confrontation** (`#161`: ballroom ring-removal). |
| **5** | **Car / Driveway / Parking Lot** | Leaving with another man's car, SUV parking lot ambush (`#38`, `#211`) | **15s car-boarding + drive-away + kitchen teleport** (`#38`); 3 people cramped behind closed dark car glass | `CAR_SCENE`. **Single-Location 15s Lock** (zero outdoor→indoor teleport) + **Parked-Car Continuity Lock** (never climb in & drive away inside 15s; stage open-air beside parked car / open door). |
| **6** | **Smartphone / Photo / Envelope Proof** | Showing photo/text proof on phone or revealing document (`#120`, `#211`, `#127`) | Bright glowing screen turned to camera, smartphone morphing into paper/book, wrong image drawn on raised photo | `PHONE_PROOF` (for phone screen). Dim matte-black phone angled strictly inward; explicitly name visible subject of any printed photo/document. |
| **7** | **Unseen Behind-Back Physical Touch** | Off-screen hand touches wife's shoulder from behind (`#120` / `row_105.md`) | Hand placed on near shoulder makes target turn head while asking `"Who..."`; hand near neck looks like choking; invented 3rd man | `SHOULDER_TOUCH` + `custom_hooks/row_105.md`. Strict 2-character horizontal 75–90° profile + 25–30% dark back-edge space + hand rests **lightly & flatly ONLY on outer top deltoid cap of FAR shoulder** (anti-neck-grab / anti-choking lock) + `0` cuts. |
| **8** | **Physical Fall / Shove / Injury / Collapse** | Shoved onto patio ground (`#127` / `row_111.md`), tripping over rolling office chair (`#40` / `row_36.md`) | Vague `"lies"` on patio → SV3 draws wicker armchair → Beat 2 awkward bend + drifting chair (`#992`); backward fall over rolling chair breaks anatomy (`#991`); blood triggers safety block | **Knocked-Down One-Knee Lock** (`row_111.md` + general rule): ban vague `"lies"` & foreground chairs; stage kneeling on 1 knee with 1 palm braced on bare floor (low-angle `50mm`). For chair-trip injury (`row_36.md`), replace with **clutching chest in sudden heart pain & sinking to one knee** (zero blood). |
| **9** | **Beach / Pool / High-CTR Sensual / Policy-Sensitive** | Hawaii bikini lap embrace (`#229` / `row_182.md`), maid costume + blindfold + 3 men (`#87` / `row_72.md`) | Muse safety filter blocks `"daybed"`, explicit intimacy, or maid+blindfold; SV3 puts suits on beach or sterile frumpy outfits | Ban `"daybed"` → use `"cushioned beach lounger"` / `"beach chair"`; natural venue-authentic beachwear (`row_182.md`). For ultra-high-CTR policy-sensitive hooks (`row 72`), route directly to **MiniMax H3 `SV33`** (`h3_priority_rows: [72]`, `no_soften_policy_rows: [72]`). All other Muse blocks use **3-step auto-rescue**: `Pass 0 Muse → Pass 1 PROMPT_ADJUST_NOTE → Tier-2 Image Soften → Final Emergency H3 SV33`. |
| **10** | **Big Screen / Child / Senior / Inner Thought** | Wedding/gala LED projector reveal; living child (<18) or senior (55+) on screen; unspoken private realization | Missing screen at Frame 0; adults accidentally tagged as kids (`"boyfriend"`, `"Children's Foundation"`); 22yo glamorous mom/grandma; unnatural spoken self-incrimination | `BIG_SCREEN` (visible background screen at Frame 0); `CHILD_MINOR` (ONLY living minor `<18` physically on screen); `SENIOR` (ONLY living 55+ physically on screen); `INNER_VO` (closed-mouth voiceover when ending is unspoken thought). |

---

## 2. Deterministic Tag Decision Matrix (Exact Rules for Any New Hook)

When evaluating a **new hook** for Google Sheet `Content AI` (`columns I:U`), ALWAYS evaluate **THE 15-SECOND CLIMAX SCENE**, NOT merely the opening backstory!

1. **`STANDARD` (`Col I`):** Tick `X` **ONLY IF** NO other structural tag (`J:T`) applies. **NEVER** tick `STANDARD` together with any other tag.
2. **`DOOR_REVEAL` (`Col J`):** Tick `X` **ONLY IF** a **closed solid door physically swings open during Beats 3–4 (`09–11s`)** to reveal an unexpected newcomer/witness who was hidden behind it at Frame 0.
   - *DO NOT tick* if the door is already open at Frame 0 (`#167` row 148) or characters only talk at a porch doorway.
3. **`COVERT_PA2` (`Col K`) vs `COVERT_PA1` (`Col L`):**
   - Tick `COVERT_PA2` **ONLY IF** the 15s scene is a **covert eavesdrop** (`00–09.5s` hidden observer silhouette listening to unaware speaker(s)) **AND** the observer turns/whispers/reacts at `09.5–15s`.
   - Tick `COVERT_PA1` **ONLY IF** the 15s scene is a **pure covert eavesdrop** for all 15s with **0 spoken lines from the observer**.
   - *DO NOT tick either* when eavesdropping only happened *"last night / earlier"* and the 15s climax is a **face-to-face direct confrontation** (`#86` row 71, `#148` row 130).
   - *Mutually exclusive:* Never tick both `COVERT_PA1` and `COVERT_PA2`. Never pair `COVERT_PA2` with `DOOR_REVEAL` (they prescribe opposite camera geometries!).
4. **`SHOULDER_TOUCH` (`Col M`):** Tick `X` ONLY when an unseen off-screen hand touches a character's shoulder from behind (`row 105` / `#120`). Requires `custom_hooks` far-shoulder + anti-choking geometry.
5. **`PHONE_PROOF` (`Col N`):** Tick `X` when a character shows or reads decisive photo/text evidence on a smartphone screen during the 15s clip.
6. **`PHONE_CALL` (`Col O`):** Tick `X` when live phone/speakerphone/voicemail audio plays during the 15s clip.
   - *Reminder:* On non-covert `PHONE_CALL` hooks, pipeline automatically enforces **NO 1-Person Solo Man Phone Call** (flips camera to female-lead/party end or stages in-person confrontation).
7. **`BIG_SCREEN` (`Col P`):** Tick `X` when a ballroom/wedding/stage projector or LED wall reveals shocking photos/video/text at climax.
8. **`CAR_SCENE` (`Col Q`):** Tick `X` ONLY when the 15s confrontation physically takes place **beside/around a parked vehicle** (`#38`, `#211`). *DO NOT tick* if the car only appears in another part of the story while the 15s clip is indoors (`#228` row 181).
9. **`CHILD_MINOR` (`Col R`):** Tick `X` ONLY when a **living minor (`age < 18`) physically appears in Frame 0**. Never trigger on `"boyfriend"`, `"girlfriend"`, `"Children's Foundation"`, or unborn pregnancy mentions (`#220`, `#228`).
10. **`SENIOR` (`Col S`):** Tick `X` ONLY when a **living elderly person (`age >= 55`, e.g., grandmother, grandfather, silver-haired senior attorney/parent) physically appears in Frame 0**. Never trigger on `"senior manager/director"` or deceased relatives.
11. **`INNER_VO` (`Col T`):** Tick `X` when the climax twist is an **unspoken private thought or silent text realization** that would sound fake if spoken aloud to people in the room.
12. **`SKIP_HOOK` (`Col U`):** Tick `X` only for permanently paused/broken hooks.
13. **When to create a dedicated `references/custom_hooks/row_<N>.md`:**
    - ONLY when a hook has **unique physics, strict staging geometry, special high-CTR costume, or custom plot replacement** that generic tags cannot safely express (e.g., `row_30.md` 6A/4B cliffhanger split, `row_36.md` rolling-chair → heart-pain swap, `row_72.md` H3 maid+blindfold formula, `row_105.md` far-shoulder anti-choking touch, `row_111.md` one-knee bare-ground shove, `row_182.md` Hawaii beachwear lap embrace).

---

## 3. Master Bug Ledger — Recent Cycle Breakthroughs (`#33`–`#41`, Extending `qa_checklist.md` `#1`–`#32`)

| # | Defect Discovered | Root Cause | Permanent Fix (Prompt / Code / Validator) |
| :-: | :--- | :--- | :--- |
| **33** | **Lifeless / wax-statue background crowd** | Old QA locks removed crowd completely OR packed 10+ sharp extras with hands-over-mouths/phones + `"remain frozen"` | `prompt_video_15s.md` + `validators.py`: Cap `4–6` staggered blurred adults (`85mm f/1.8`), ban hands-over-mouth/phones at Frame 0, ban `remain frozen`/`fall completely still`, require 1 prop-free micro-action (`0–6s`). |
| **34** | **Flat Muse acting vs cartoon shouting / `"Hah!"` clichés / phantom table slams** | Muse Video 2 defaults to calm/flat; over-pushing made all 3 characters scream, start with `"Hah!"`, and slam nonexistent tables | `prompt_video_15s.md` + `validators.py` + `audio_bgm.py`: **3 `_intense` (`01–03`, max 1 raised beat, zero `"Hah!"`, zero phantom slams) + 7 Expressive Natural (`04–10`)**, Role-Based Emotional Contrast, sidechain BGM (`0.22` + `+1.5dB @ 3.2kHz` EQ on `_intense`, `0.21` natural, `0.11` covert). |
| **35** | **Awkward self-incriminating Beat-4 narration & rigid 5/10 cut lock** | Forcing identical verbatim Beat-4 line turned first-person narration into unnatural speech (`"The man who knows all my secrets!"`); rigid 5/10 cut lock made videos mechanical | `config.json` (`require_identical_cliffhanger: false`), `prompt_video_15s.md`: **Natural Cliffhanger Conversion** (3–4 authentic variations) + **Director-Driven Natural Editing (`0–2` motivated cuts; `0` on `COVERT`/`SHOULDER_TOUCH`)**. |
| **36** | **Safety censorship (`daybed`, Row 72) & H3 `768x1344` false deletion** | `"daybed"` tripped Muse bed filter; `_quick_auto_heal_check` deleted valid H3 `768x1344` MP4s; TopAI Pass-1 branch lacked final H3 rescue | `validators.py` bans `daybed`; `topai_api.py` accepts `768x1344` + supports `provider="h3_sv33"`; `batch_runner.py` enforces **4-stage rescue**: `Muse Pass 0 → PROMPT_ADJUST_NOTE Pass 1 → Image Soften Tier 2 → Final Emergency H3 SV33`. |
| **37** | **Open-door knocking SFX hallucination (`#985`) & backstory `COVERT` mistag (`#86`, `#148`)** | Beat 1 wrote `"fist lowers after the last pound"` on an already-open door → Muse added knocking sound; backstory eavesdrop rows ticked `COVERT_PA2` | `prompt_video_15s.md` (`OPEN-DOOR NO-KNOCK LOCK`) + `validators.py` (`check_open_door_knock_conflict`) + Sheet tag audit (`row 71`, `row 148`). |
| **38** | **`SHOULDER_TOUCH` head-turn & neck-grab choking illusion (`#986`)** | Generic `"rear shoulder"` put hand on near shoulder (causing Claire to turn head) or too close to neck (looking like choking) | `row_105.md` + `hook_tag_rules.json`: **Outer Top Deltoid Cap of FAR Shoulder** + **Anti-Neck-Grab / Anti-Choking Lock** + strict profile lock (`4/4` 10/10 verified). |
| **39** | **Smug Beat 2 after hard criminal proof (`#987`) & 1-man solo phone call (`#988`, `#989`)** | Blanket `"defensive denial Beats 1–2"` kept Madison smug after forged `$420k` loan proof; `PHONE_CALL` staged lone man in office/kitchen | `prompt_video_15s.md` + `hook_tag_rules.json` + `validators.py`: **Evidence-Driven Beat-2 Breakdown** + **NO 1-PERSON SOLO PHONE-CALL LOCK** (exempt `COVERT_PA1/PA2`). |
| **40** | **15s car-boarding + kitchen teleport (`#990`) & rolling-chair fall (`#991`)** | Multi-location jump + car driving away inside 4s broke physics; backward fall over rolling chair broke anatomy | `prompt_video_15s.md` + `hook_tag_rules.json` (`CAR_SCENE` Single-Location & Parked-Car Lock) + `validators.py` (`check_car_teleport_or_drive_away`) + `custom_hooks/row_36.md` (clutching chest heart-pain swap). |
| **41** | **Vague `"lies"` on patio → SV3 armchair + awkward Beat-2 bend & drifting chair (`#992`)** | Writing `"Daniel lies RIGHT foreground"` without ground posture + 9:16 vertical height gap caused SV3 to draw a wicker armchair | `prompt_video_15s.md` (`KNOCKED-DOWN POSTURE LOCK`) + `custom_hooks/row_111.md` (kneeling on 1 knee on bare stone floor, zero foreground chairs) + `validators.py` (`check_vague_lies_on_patio`). |

---

## 4. Provider Economics, Concurrency & Audio Policy (Locked)

- **Tier 1 (Default Priority — Cheap & Equal Quality):** **MGMUSE (`12` workers, `~170đ/clip`) ≈ MuseFlows (`10` workers, `~160–187đ/clip`)**. Always saturate Tier 1 first.
- **Tier 2 (Overflow / First-Frame Lock / Safety Bypass):** **TopAI Muse (`SV59` / `SV58` / `SV58-HD`, `~304đ/clip`)**. Treat TopAI Muse as distinct from MGMUSE/MuseFlows.
- **Tier 3 (Priority for Row 72 & Final Emergency Rescue ONLY):** **MiniMax H3 `SV33` (`minimax-h3-s8-720p`, `1.620đ/clip`, `768x1344`, `8` workers)**. Never waste H3 on normal hooks that Muse handles well.
- **Audio BGM (`scripts/audio_bgm.py`):** Lossless `-c:v copy` FFmpeg sidechain ducking; raw MP4s preserved in `DATA/videos_raw/`. Volumes: `0.11` (`COVERT_PA1/PA2`), `0.21` (Expressive Natural `04–10`), `0.22` + `+1.5dB @ 3.2kHz` EQ (`_intense` `01–03`).
