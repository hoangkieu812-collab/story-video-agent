"""Automated Hook Classifier, Bug-Risk Detector & Google Sheet Tag Auditor.

Encodes the permanent Knowledge Backbone (`references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md`)
so every brand-new hook (or existing Sheet row) gets deterministic, climax-focused
tag recommendations, risk flags, and custom-hook guidance without ever forgetting
historical failure modes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
CUSTOM_HOOKS_DIR = SKILL_DIR / "references" / "custom_hooks"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pipeline_manager as pm  # noqa: E402

ALL_TAGS = [
    "STANDARD",
    "DOOR_REVEAL",
    "COVERT_PA2",
    "COVERT_PA1",
    "SHOULDER_TOUCH",
    "PHONE_PROOF",
    "PHONE_CALL",
    "BIG_SCREEN",
    "CAR_SCENE",
    "CHILD_MINOR",
    "SENIOR",
    "INNER_VO",
]

TAG_COL_MAP = {
    "STANDARD": "I",
    "DOOR_REVEAL": "J",
    "COVERT_PA2": "K",
    "COVERT_PA1": "L",
    "SHOULDER_TOUCH": "M",
    "PHONE_PROOF": "N",
    "PHONE_CALL": "O",
    "BIG_SCREEN": "P",
    "CAR_SCENE": "Q",
    "CHILD_MINOR": "R",
    "SENIOR": "S",
    "INNER_VO": "T",
    "SKIP_HOOK": "U",
}


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\r", " ").replace("\n", " ")).strip()


def _split_hook_sections(text: str) -> tuple[str, str, str]:
    """Split hook into opening (~45%), middle, and climax_tail (~45%) on safe word boundaries."""
    clean = _clean_text(text)
    n = len(clean)
    if n < 220:
        return clean, clean, clean
    o_end = clean.find(" ", int(n * 0.42))
    t_start = clean.rfind(" ", 0, int(n * 0.55))
    o_end = o_end if o_end != -1 else int(n * 0.45)
    t_start = t_start if t_start != -1 else int(n * 0.55)
    return clean[:o_end], clean[int(n * 0.25) : int(n * 0.75)], clean[t_start:]


def _has_living_child_in_scene(text: str) -> bool:
    """Detect living minor (<18) physically present (avoid boyfriend/girlfriend/Children's Foundation/unborn)."""
    stripped = re.sub(r"\b(?:boyfriend|girlfriend|children'?s\s+(?:foundation|hospital|charity|ward))\b", " ", text, flags=re.I)
    if re.search(r"\b(?:six|seven|eight|nine|ten|eleven|twelve|four|five|three|two)[\s-]year[\s-]old\s+(?:son|daughter|boy|girl|child|kid)\b", stripped, re.I):
        return True
    if re.search(r"\b(?:our|my|his|her)\s+(?:young\s+|little\s+)?(?:son|daughter)\b[^.]{0,80}\b(?:walked|stood|sat|whispered|asked|pointed|cried|ran|looked|held|tugged|spoke|said)\b", stripped, re.I):
        return True
    if re.search(r"\b(?:toddler|kindergarten|elementary\s+school|third\s+grade|second\s+grade)\b", stripped, re.I) and re.search(r"\b(?:said|asked|whispered|looked|stood|sat|pointed)\b", stripped, re.I):
        return True
    return False


_CAUGHT_IN_BED_RE_1 = re.compile(
    r"\b(?:found|caught|walked\s+in\s+on|discovered|saw|burst\s+in\s+on)\s+"
    r"(?:me|my\s+wife|her|my\s+husband|him|us|them)\s+"
    r"(?:(?:lying|naked|half[- ]naked|tangled|wrapped|asleep|sleeping)\s+)?"
    r"(?:in\s+bed|under\s+the\s+sheets?|between\s+the\s+sheets?)\s+with\s+"
    r"(?:another\s+(?:man|woman)|a\s+stranger|my\s+\w+|his\s+\w+|her\s+\w+|him|her)\b",
    re.IGNORECASE,
)
_CAUGHT_IN_BED_RE_2 = re.compile(
    r"\b(?:lying|naked|half[- ]naked|tangled)\s+in\s+bed\s+with\s+another\s+(?:man|woman)\b",
    re.IGNORECASE,
)
_BED_SHEET_PROMPT_RE = re.compile(
    r"(?:\bunder\s+(?:a|the)\s+sheets?|\bbeneath\s+(?:a|the)\s+sheets?|\bin\s+bed\b)",
    re.IGNORECASE,
)
_BARE_SHOULDERS_PROMPT_RE = re.compile(
    r"(?:\bbare\s+shoulders?\b|\bshirtless\b|\bnaked\s+shoulders?\b)",
    re.IGNORECASE,
)


def is_caught_in_bed_affair_hook(text: str) -> bool:
    """Return True ONLY for physical caught-in-bed affair scenes (excludes figurative 'sleeping with')."""
    if not text:
        return False
    return bool(_CAUGHT_IN_BED_RE_1.search(text) or _CAUGHT_IN_BED_RE_2.search(text))


def is_bed_bare_shoulders_image_prompt(text: str) -> bool:
    """Return True when a Frame-0 image prompt depicts people in bed / under sheets with bare shoulders."""
    if not text:
        return False
    return bool(_BED_SHEET_PROMPT_RE.search(text) and _BARE_SHOULDERS_PROMPT_RE.search(text))


def _has_living_senior_in_scene(text: str) -> bool:
    """Detect living elderly/senior (55+) physically present (avoid job titles 'senior director' & deceased)."""
    stripped = re.sub(
        r"\b(?:senior\s+(?:director|manager|partner|vice|vp|executive|events|analyst|consultant|advisor|engineer|associate)|late\s+(?:father|mother|grandmother|grandfather)|passed\s+away|died\s+at)\b",
        " ",
        text,
        flags=re.I,
    )
    if re.search(r"\b(?:grandmother|grandfather|grandma|grandpa|elderly|silver[\s-]haired|gray[\s-]haired|grey[\s-]haired)\b", stripped, re.I):
        return True
    if re.search(r"\b(?:6\d|7\d|8\d)[\s-]year[\s-]old\b", stripped, re.I):
        return True
    if re.search(r"\b(?:mother[\s-]in[\s-]law|father[\s-]in[\s-]law|my\s+father|my\s+mother|her\s+father|her\s+mother|his\s+father|his\s+mother)\b[^.]{0,90}\b(?:stood|walked|entered|spoke|said|sat|looked|slapped|handed|stepped)\b", stripped, re.I):
        return True
    return False


def classify_hook(
    hook_text: str,
    *,
    row_index: int | None = None,
    sheet_number: str | None = None,
    current_tags: list[str] | None = None,
) -> dict[str, Any]:
    """Classify a hook into recommended tags, archetypes, risk flags, and Sheet conflict warnings."""
    full = _clean_text(hook_text)
    full_low = full.lower()
    opening, _mid, tail = _split_hook_sections(full)
    open_low = opening.lower()
    tail_low = tail.lower()

    rec_tags: list[str] = []
    reasons: dict[str, str] = {}
    risks: list[str] = []
    archetypes: list[str] = []
    custom_hook_notes: list[str] = []

    # 1. SHOULDER_TOUCH
    if re.search(r"\b(?:hand\s+on\s+(?:my|her|his)\s+shoulder\s+from\s+behind|placed\s+a\s+hand\s+on\s+(?:my|her|his)\s+shoulder)\b", full_low):
        rec_tags.append("SHOULDER_TOUCH")
        reasons["SHOULDER_TOUCH"] = "Unseen off-screen hand touches shoulder from behind."
        archetypes.append("7. Unseen Behind-Back Touch")
        risks.append("RISK_SHOULDER_TOUCH_GEOMETRY")
        custom_hook_notes.append("Enforce horizontal 75-90deg profile + outer top deltoid cap of FAR shoulder + anti-neck-grab/anti-choking lock + 0 cuts.")

    # 2. BIG_SCREEN (strictly public projector / LED wall / stage screen — never phone screen)
    if re.search(
        r"\b(?:projector|projection\s+screen|big\s+screen|giant\s+screen|led\s+(?:screen|wall)|stage\s+screen|ballroom\s+screen|screen\s+behind\s+(?:us|them|her|him)|projected\s+onto)\b",
        full_low,
    ):
        rec_tags.append("BIG_SCREEN")
        reasons["BIG_SCREEN"] = "Public venue projector/LED screen reveal."
        archetypes.append("10. Big Screen Reveal")

    # 3. DOOR_REVEAL (strict: closed door opens / key clicks / footsteps enter doorway at climax)
    has_climax_door_arrival = bool(
        re.search(
            r"\b(?:door\s+(?:swung|opened|clicked\s+open|flew\s+open|pushed\s+open)|key\s+(?:turned|clicked)\s+in\s+the\s+(?:front\s+)?(?:door|lock)|"
            r"stepped\s+(?:into\s+the\s+doorway|through\s+the\s+(?:front\s+)?door)|someone\s+(?:walked|stepped)\s+(?:in|through\s+the\s+door)|"
            r"pounding\s+on\s+(?:our|the)\s+front\s+door|front\s+door\s+opened|walked\s+through\s+the\s+entrance|the\s+door\s+behind\s+(?:her|him|us|me)\s+opened|"
            r"someone\s+was\s+coming\s+to\s+see|look\s+toward\s+the\s+front\s+door)\b",
            tail_low,
        )
    )
    # Exclude cases where someone only stood at an already-open door/porch talking without an arrival twist
    has_porch_talk_only = bool(
        re.search(r"\b(?:next\s+morning|before\s+sunrise)\b", tail_low)
        and re.search(r"\b(?:pounded|knocked)\s+on\s+(?:my|the)\s+door\b", full_low)
        and not re.search(r"\b(?:door\s+(?:swung|flew|clicked)\s+open|stepped\s+into\s+the\s+doorway|walked\s+in\s+behind)\b", tail_low)
    )
    if has_climax_door_arrival and not has_porch_talk_only:
        rec_tags.append("DOOR_REVEAL")
        reasons["DOOR_REVEAL"] = "Climax features closed door/entrance opening to reveal surprise arrival."
        archetypes.append("2. Surprise Doorway Arrival")

    # 4. COVERT_PA2 / COVERT_PA1 (strict: distinguish climax eavesdrop vs backstory-only eavesdrop!)
    covert_pat = (
        r"\b(?:unaware\s+(?:that\s+)?(?:I|my\s+husband|he|she)\s+was\s+(?:standing|listening|watching|hiding)|"
        r"stood\s+(?:frozen\s+)?(?:outside|behind)\s+the\s+(?:kitchen|bathroom|bedroom|sliding\s+glass|office|closed)\s+(?:door|wall)|"
        r"standing\s+(?:just\s+)?(?:outside|behind)\s+the\s+(?:kitchen|bathroom|bedroom|sliding\s+glass|wall|door)|"
        r"behind\s+the\s+(?:kitchen\s+wall|sliding\s+glass\s+door|bedroom\s+door|bathroom\s+door)|"
        r"thought\s+I\s+was\s+(?:asleep|upstairs|gone|out\s+of\s+town)|believing\s+I\s+was\s+(?:asleep|upstairs|helpless)|"
        r"eavesdrop|overheard\s+my\s+wife|heard\s+my\s+wife\s+(?:whisper|laugh|say|tell))\b"
    )
    covert_in_open = bool(re.search(covert_pat, open_low))
    covert_in_tail = bool(re.search(covert_pat, tail_low))
    direct_face_to_face_tail = bool(
        re.search(
            r"\b(?:looked\s+(?:directly\s+)?at\s+(?:me|her|him)|stared\s+(?:directly\s+)?at\s+(?:me|her|him)|"
            r"turned\s+to\s+(?:me|her|him)|faced\s+(?:me|her|him)|walked\s+(?:in|into\s+the\s+room)|stepped\s+out|"
            r"reached\s+the\s+bedroom\s+and\s+stopped\s+in\s+the\s+doorway)\b",
            tail_low,
        )
    )
    if covert_in_tail and not has_climax_door_arrival:
        # Decide PA1 (pure silent eavesdrop) vs PA2 (observer reacts/turns/whispers/acts)
        observer_reacts_or_acts = bool(
            re.search(r"\b(?:i\s+(?:smiled|whispered|pulled\s+out\s+my\s+phone|recorded|texted|called|realized|knew)|set\s+in\s+motion)\b", tail_low)
        )
        ctag = "COVERT_PA2" if observer_reacts_or_acts else "COVERT_PA1"
        rec_tags.append(ctag)
        reasons[ctag] = "Climax itself takes place as covert eavesdropping behind door/wall/glass."
        archetypes.append("3. Covert Eavesdrop / Spying")
    elif covert_in_open and direct_face_to_face_tail:
        risks.append("RISK_HYBRID_COVERT_VS_DIRECT")
        custom_hook_notes.append(
            "Opening mentions eavesdropping, but climax tail is face-to-face/confrontation — DO NOT auto-force COVERT_PA2 if 15s clip stages direct confrontation!"
        )
    elif covert_in_open and not has_climax_door_arrival and not direct_face_to_face_tail:
        # Classic covert hook whose dramatic peak IS the eavesdrop (e.g., #28, #85, #220, #228)
        observer_reacts_or_acts = bool(
            re.search(r"\b(?:i\s+(?:smiled|whispered|pulled\s+out\s+my\s+phone|recorded|texted|called|realized|knew)|set\s+in\s+motion)\b", tail_low)
        )
        ctag = "COVERT_PA2" if observer_reacts_or_acts else "COVERT_PA1"
        rec_tags.append(ctag)
        reasons[ctag] = "Core dramatic peak is covert eavesdropping behind door/wall/glass."
        archetypes.append("3. Covert Eavesdrop / Spying")

    # 5. PHONE_PROOF
    if re.search(
        r"\b(?:sent\s+me\s+a\s+photo|showed\s+(?:her|him|them)\s+(?:the\s+)?(?:photo|picture|screen|message|text|video)|"
        r"text\s+message|messages?\s+(?:on|from)\s+(?:her|his|my)\s+(?:phone|tablet)|screenshot|notification\s+lit\s+up|"
        r"held\s+up\s+(?:my|his|her)\s+phone|angled\s+the\s+(?:phone|screen)|photo\s+with\s+one\s+message)\b",
        full_low,
    ):
        rec_tags.append("PHONE_PROOF")
        reasons["PHONE_PROOF"] = "Smartphone photo/text proof is shown or read."
        archetypes.append("6. Smartphone / Document Proof")

    # 6. PHONE_CALL
    if re.search(
        r"\b(?:my\s+phone\s+rang|answered\s+(?:the\s+phone|it|the\s+call)|speakerphone|on\s+speaker|voicemail|"
        r"whispering\s+into\s+her\s+phone|into\s+her\s+phone|voice\s+came\s+through|through\s+the\s+phone|"
        r"called\s+(?:me|her|him|my\s+attorney|my\s+lawyer)|picked\s+up\s+the\s+phone|she\s+called)\b",
        full_low,
    ):
        rec_tags.append("PHONE_CALL")
        reasons["PHONE_CALL"] = "Live phone call, speakerphone, or voicemail audio in hook."
        archetypes.append("4. Remote Phone Call / Voicemail")
        if "COVERT_PA1" not in rec_tags and "COVERT_PA2" not in rec_tags:
            risks.append("RISK_SOLO_PHONE_CALL")

    # 7. CAR_SCENE (only when car/driveway/SUV is integral to the confrontation, not indoor kitchen covert)
    car_in_tail = bool(
        re.search(
            r"\b(?:sedan|suv|luxury\s+car|his\s+car|her\s+car|passenger\s+door|driver'?s?\s+seat|behind\s+the\s+wheel|"
            r"parking\s+lot|driveway|headlights|pulled\s+into\s+the\s+driveway|climbed\s+into\s+the\s+car)\b",
            tail_low,
        )
    )
    car_in_open = bool(
        re.search(r"\b(?:walked\s+toward\s+another\s+man'?s\s+car|luxury\s+sedan|parking\s+lot|black\s+suv)\b", open_low)
    )
    if (car_in_tail or car_in_open) and not ("COVERT_PA2" in rec_tags and re.search(r"\bkitchen\s+wall\b", open_low)):
        rec_tags.append("CAR_SCENE")
        reasons["CAR_SCENE"] = "Confrontation involves parked car / driveway / parking lot."
        archetypes.append("5. Car / Driveway / Parking Lot")
        if re.search(r"\b(?:climbed\s+into\s+the\s+car|pulled\s+away|drove\s+away|taillights)\b", full_low):
            risks.append("RISK_CAR_DEPARTURE_TELEPORT")

    # 8. CHILD_MINOR
    if _has_living_child_in_scene(full):
        rec_tags.append("CHILD_MINOR")
        reasons["CHILD_MINOR"] = "Living minor (<18) physically appears in hook."
        risks.append("RISK_CHILD_AGE_LEAK")

    # 9. SENIOR
    if _has_living_senior_in_scene(full):
        rec_tags.append("SENIOR")
        reasons["SENIOR"] = "Living senior (55+, e.g. elderly parent/grandparent/silver-haired attorney) appears in hook."
        risks.append("RISK_SENIOR_AGE_LEAK")

    # 10. INNER_VO (unspoken realization / private narration climax)
    if re.search(
        r"\b(?:realized\s+that|didn'?t\s+say\s+a\s+word|said\s+nothing|had\s+no\s+idea\s+(?:what|who)|"
        r"never\s+expected|my\s+blood\s+(?:went|ran)\s+cold|she\s+still\s+had\s+no\s+idea|only\s+the\s+beginning)\b",
        tail_low,
    ) and not re.search(r'[“"][^"”]{8,}[”"]\s*$', tail.strip()):
        rec_tags.append("INNER_VO")
        reasons["INNER_VO"] = "Climax closes on unspoken realization/narration (eligible for INNER_VO or natural cliffhanger conversion)."

    # Specific physical / policy risk detectors (for custom_hooks guidance!)
    if re.search(r"\b(?:daybed|beach|hawaii|resort\s+pool|bikini|poolside|cabana|swimsuit)\b", full_low):
        risks.append("RISK_DAYBED_BEACH")
        archetypes.append("9. Beach / Pool / Policy-Sensitive")
        custom_hook_notes.append("Ban 'daybed' (use cushioned beach lounger/beach chair); enforce venue-authentic beachwear (no suits on beach).")

    if re.search(r"\b(?:blindfold|french\s+maid|maid\s+(?:costume|outfit|uniform)|dressed\s+as\s+a\s+maid)\b", full_low):
        risks.append("RISK_HIGH_CTR_COSTUME_H3")
        archetypes.append("9. High-CTR Policy-Sensitive (H3 SV33)")
        custom_hook_notes.append("Route directly to MiniMax H3 SV33 (`h3_priority_rows` + `no_soften_policy_rows`); do NOT sterilize costume.")

    if is_caught_in_bed_affair_hook(full):
        risks.append("RISK_CAUGHT_IN_BED_H3")
        archetypes.append("9. High-CTR Policy-Sensitive (H3 SV33)")
        custom_hook_notes.append("Route directly to MiniMax H3 SV33 (`h3_priority_rows` + `no_soften_policy_rows`) with 25–30 spoken words lock.")

    if re.search(r"\b(?:shoved\s+(?:my\s+husband|him|me)\s+to\s+the\s+(?:ground|floor)|lay\s+sprawled|knocked\s+(?:him|me)\s+(?:down|flat)|fell\s+to\s+the\s+(?:ground|floor))\b", full_low):
        risks.append("RISK_KNOCKED_DOWN_FLOOR")
        archetypes.append("8. Physical Fall / Shove / Injury")
        custom_hook_notes.append("Apply KNOCKED-DOWN ONE-KNEE POSTURE (kneeling on 1 knee on bare floor, palm braced, ZERO foreground chairs, ban vague 'lies').")

    if re.search(r"\b(?:rolling\s+(?:office\s+)?chair|crashed\s+sideways\s+into\s+the\s+corner\s+of|hit\s+the\s+desk|blood\s+spreading|bleeding\s+on\s+the\s+floor)\b", full_low):
        risks.append("RISK_ROLLING_CHAIR_FALL")
        archetypes.append("8. Physical Fall / Shove / Injury")
        custom_hook_notes.append("Avoid rolling-chair collision/blood; replace with clean clutching-chest heart-pain collapse onto one knee.")

    if re.search(r"\b(?:pounded|pounding|knocked|knocking)\s+on\s+(?:my|our|the)\s+(?:front\s+)?door\b", full_low) and "DOOR_REVEAL" not in rec_tags:
        risks.append("RISK_OPEN_DOOR_KNOCK")
        custom_hook_notes.append("Ensure Beat 1 NEVER says 'fist lowers after last pound/knock' if Frame 0 door is already open.")

    if re.search(r"\b(?:party|bar|club|nightclub|banquet|ballroom|wedding|anniversary\s+dinner|gala|restaurant|rooftop|backyard\s+party)\b", full_low):
        archetypes.append("1. Public Party / Bar / Banquet Confrontation")

    if not rec_tags:
        rec_tags = ["STANDARD"]
        reasons["STANDARD"] = "Standard face-to-face dramatic confrontation with no specialized structural tag required."
    if not archetypes:
        archetypes.append("1. Standard Face-to-Face Confrontation")

    # Compare against current Sheet tags (if provided) and detect structural conflicts!
    conflicts: list[dict[str, str]] = []
    cur = [t.strip() for t in (current_tags or []) if t and t.strip()]
    cur_set = set(cur)

    if "STANDARD" in cur_set and len(cur_set - {"STANDARD", "SKIP_HOOK"}) > 0:
        conflicts.append({
            "severity": "HIGH",
            "code": "STANDARD_WITH_ACTIVE_TAGS",
            "detail": f"STANDARD is ticked alongside active tags {sorted(cur_set - {'STANDARD'})}; untick STANDARD.",
        })
    if "COVERT_PA1" in cur_set and "COVERT_PA2" in cur_set:
        conflicts.append({
            "severity": "HIGH",
            "code": "BOTH_COVERT_PA1_AND_PA2",
            "detail": "Both COVERT_PA1 and COVERT_PA2 are ticked; pick ONLY ONE.",
        })
    if ("COVERT_PA2" in cur_set or "COVERT_PA1" in cur_set) and "DOOR_REVEAL" in cur_set:
        conflicts.append({
            "severity": "HIGH",
            "code": "COVERT_AND_DOOR_REVEAL_CLASH",
            "detail": "COVERT and DOOR_REVEAL prescribe conflicting camera geometries (telephoto silhouette vs open-door arrival). Verify which scene is the 15s climax and drop the other!",
        })
    if ("COVERT_PA2" in cur_set or "COVERT_PA1" in cur_set) and "RISK_HYBRID_COVERT_VS_DIRECT" in risks:
        conflicts.append({
            "severity": "MEDIUM",
            "code": "HYBRID_COVERT_DIRECT_CLIMAX",
            "detail": "Hook starts with eavesdropping but ends face-to-face. Check whether you want 100% covert eavesdrop OR direct confrontation (if direct, remove COVERT so _intense + BGM 0.21-0.22 stay active).",
        })
    if "CAR_SCENE" in cur_set and "CAR_SCENE" not in rec_tags:
        conflicts.append({
            "severity": "MEDIUM",
            "code": "UNUSED_CAR_SCENE",
            "detail": "CAR_SCENE is ticked even though primary 15s climax appears indoors (e.g. indoor covert kitchen call).",
        })
    if "DOOR_REVEAL" in cur_set and "DOOR_REVEAL" not in rec_tags:
        conflicts.append({
            "severity": "MEDIUM",
            "code": "DOOR_REVEAL_WITHOUT_ARRIVAL",
            "detail": "DOOR_REVEAL is ticked but climax tail does not clearly show a closed door swinging open for a surprise arrival.",
        })
    if "CHILD_MINOR" in rec_tags and "CHILD_MINOR" not in cur_set:
        conflicts.append({
            "severity": "MEDIUM",
            "code": "MISSING_CHILD_MINOR",
            "detail": "Hook appears to include a living minor (<18) in scene, but CHILD_MINOR is not ticked.",
        })
    if "SENIOR" in rec_tags and "SENIOR" not in cur_set:
        conflicts.append({
            "severity": "LOW",
            "code": "MISSING_SENIOR",
            "detail": "Hook appears to include a living senior (55+) in scene, but SENIOR is not ticked.",
        })
    if "BIG_SCREEN" in rec_tags and "BIG_SCREEN" not in cur_set:
        conflicts.append({
            "severity": "HIGH",
            "code": "MISSING_BIG_SCREEN",
            "detail": "Hook clearly involves a projector/big screen reveal, but BIG_SCREEN is not ticked.",
        })

    custom_file = None
    if row_index is not None and (CUSTOM_HOOKS_DIR / f"row_{row_index}.md").exists():
        custom_file = f"custom_hooks/row_{row_index}.md"
    elif sheet_number and (CUSTOM_HOOKS_DIR / f"hook_{sheet_number}.md").exists():
        custom_file = f"custom_hooks/hook_{sheet_number}.md"

    needs_custom = bool(
        {"RISK_SHOULDER_TOUCH_GEOMETRY", "RISK_HIGH_CTR_COSTUME_H3", "RISK_CAUGHT_IN_BED_H3", "RISK_ROLLING_CHAIR_FALL"} & set(risks)
    ) and not custom_file

    return {
        "row_index": row_index,
        "sheet_number": sheet_number,
        "current_tags": cur,
        "recommended_tags": rec_tags,
        "tag_reasons": reasons,
        "archetypes": sorted(set(archetypes)),
        "risks": sorted(set(risks)),
        "conflicts": conflicts,
        "existing_custom_hook": custom_file,
        "needs_custom_hook": needs_custom,
        "custom_hook_notes": custom_hook_notes,
    }


def cmd_classify(args: argparse.Namespace) -> int:
    text = ""
    row_idx = args.row
    stt = None
    cur_tags: list[str] = []
    if args.text:
        text = args.text
    elif args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    elif args.row is not None:
        cfg = pm.load_config()
        rows = pm.gsheets_read_matrix(cfg["sheet"]["spreadsheet_id"], cfg["sheet"]["sheet_name"])[0]
        hdr = rows[0]
        row = rows[args.row - 1]
        stt = str(row[0]).strip() if len(row) > 0 else ""
        text = str(row[1]) if len(row) > 1 else ""
        cur_tags = [
            hdr[i].strip()
            for i in range(8, min(len(hdr), len(row)))
            if str(row[i]).strip().upper() in ("X", "TRUE", "1", "YES")
        ]
    else:
        print("Provide --text, --file, or --row", file=sys.stderr)
        return 2

    res = classify_hook(text, row_index=row_idx, sheet_number=stt, current_tags=cur_tags)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_audit_sheet(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    rows = pm.gsheets_read_matrix(cfg["sheet"]["spreadsheet_id"], cfg["sheet"]["sheet_name"])[0]
    hdr = rows[0]
    report: list[dict[str, Any]] = []
    high_cnt = 0
    med_cnt = 0
    active_cnt = 0
    skipped_cnt = 0

    for r_idx, row in enumerate(rows[1:], start=2):
        def get(i: int) -> str:
            return str(row[i]).strip() if i < len(row) and row[i] is not None else ""

        hook_text = get(1)
        if not hook_text:
            continue
        eval_status = get(5).upper()
        cur_tags = [hdr[i].strip() for i in range(8, min(len(hdr), len(row))) if get(i).upper() in ("X", "TRUE", "1", "YES")]
        is_skip = ("SKIP_HOOK" in cur_tags) or (eval_status in ("TẠM DỪNG", "CẦN SỬA", "STOP", "SKIP"))
        if is_skip:
            skipped_cnt += 1
            if not args.include_skipped:
                continue
        active_cnt += 1
        res = classify_hook(hook_text, row_index=r_idx, sheet_number=get(0), current_tags=cur_tags)
        res["eval_status"] = eval_status
        res["col_H_tags"] = get(7)
        for c in res["conflicts"]:
            if c["severity"] == "HIGH":
                high_cnt += 1
            elif c["severity"] == "MEDIUM":
                med_cnt += 1
        if not args.only_issues or res["conflicts"] or res["needs_custom_hook"]:
            report.append(res)

    summary = {
        "total_active_audited": active_cnt,
        "skipped_ignored": skipped_cnt,
        "rows_with_findings": len(report),
        "high_conflicts": high_cnt,
        "medium_conflicts": med_cnt,
        "findings": report,
    }
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary if not args.compact else {k: v for k, v in summary.items() if k != "findings"}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Automated Hook Classifier, Risk Detector & Sheet Tag Auditor")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("classify", help="Classify one hook by text, file, or Sheet row")
    c.add_argument("--text", default=None)
    c.add_argument("--file", default=None)
    c.add_argument("--row", type=int, default=None)
    c.set_defaults(func=cmd_classify)

    a = sub.add_parser("audit-sheet", help="Audit all active hooks in Google Sheet Content AI")
    a.add_argument("--only-issues", action="store_true")
    a.add_argument("--include-skipped", action="store_true")
    a.add_argument("--out-json", default=None)
    a.add_argument("--compact", action="store_true")
    a.set_defaults(func=cmd_audit_sheet)
    return p


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
