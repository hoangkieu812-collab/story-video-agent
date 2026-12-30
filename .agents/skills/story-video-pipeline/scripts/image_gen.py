"""Cross-agent 9:16 Frame-0 image generator (TopAI SV3 GPT Image 2.6 Pro / OpenAI / ChatGPT Web)."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402
import topai_api  # noqa: E402
import validators  # noqa: E402

BASE_URL = "https://topai.io.vn/api"

DEFAULT_OUTFIT_POOL = [
    "short mini skirt and fitted top",
    "tailored mini shorts and silk spaghetti-strap camisole",
    "flared mini skirt and cropped fitted top",
    "tasteful micro mini dress",
    "high-waisted mini skirt and fitted off-shoulder crop top",
    "glamorous spaghetti-strap satin mini dress",
    "stylish short cocktail dress",
    "sleek slit bodycon mini dress",
    "off-shoulder satin mini dress",
    "glamorous sweetheart-neck satin mini dress",
]

DEFAULT_SCRIPT_IMAGE_TEMPLATE = (
    "Create ONE single vertical 9:16 photorealistic cinematic Frame-0 opening image "
    "(no collage, no split screen, no text or watermarks) matching the exact opening moment, "
    "camera framing, character placement, and setting of the script below.\n\n"
    "CHARACTERS:\n"
    "- Female lead: strikingly beautiful 23-year-old European woman, slim hourglass model figure, "
    "1.72m tall, wearing a glamorous short outfit suited to the story setting (such as {outfit_hint}; "
    "randomly varied among short mini skirt, mini shorts and spaghetti-strap camisole, flared mini skirt, "
    "micro mini dress, off-shoulder crop top and mini skirt, spaghetti-strap mini dress, stylish short dress, "
    "sweetheart-neck satin mini dress, or slit bodycon mini dress — must fit the exact room/space in the scene; "
    "tasteful PG-13 high-fashion glamour, no nudity).\n"
    "- Male lead(s): tall, broad-shouldered 30-year-old European man/men, 1.86m tall, wearing attire fitting "
    "the scene's space.\n"
    "- Natural interpersonal eyelines (characters look at each other or at the scene action, NEVER looking "
    "into the camera lens).\n\n"
    "COLOR & REALISM: Bright, vibrant, realistic colors; natural peach-pink skin; clear exposure; high-end "
    "American TV drama cinematography; ultra-realistic anatomy, skin, hair, clothing, and environment.\n\n"
    "OPENING FRAME 0 FOR SCRIPT {index}:\n"
    '"{script_text}"'
)


def save_png_9_16(raw_bytes: bytes, out_path: Path) -> tuple[int, int]:
    """Save image bytes as RGB PNG and gently center-crop to 9:16 if wider."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = im.convert("RGB")
        w, h = im.size
        target_w = int(round(h * 9 / 16))
        if target_w > 0 and w > target_w:
            left = (w - target_w) // 2
            im = im.crop((left, 0, left + target_w, h))
            w, h = im.size
        im.save(out_path, format="PNG")
    return w, h


def extract_frame0_blueprint(script_text: str) -> str:
    """Extract only the FRAME 0 section (through FRAME 0 LOCK) when present, excluding 15s dialogue beats."""
    text = validators.repair_mojibake(script_text.strip())
    m_start = re.search(r"FRAME 0\s*[—–-]\s*REFERENCE IMAGE AND EYELINE LOCK:\s*", text, flags=re.IGNORECASE)
    if m_start:
        rest = text[m_start.end() :]
        m_end = re.search(r"\n\s*(?:15|20)-SECOND PERFORMANCE AND DIALOGUE\s*:", rest, flags=re.IGNORECASE)
        blueprint = rest[: m_end.start()] if m_end else rest
        blueprint = re.sub(r"\s*(?:→|->)\s*", " looking directly at ", blueprint)
        return blueprint.strip()
    # Legacy script fallback: strip SCRIPT XX and original photographs line
    lines = [
        ln for ln in text.splitlines()
        if not re.match(r"^(?:SCRIPT\s+\d+|The characters' appearances must be taken)", ln.strip(), re.IGNORECASE)
    ]
    return "\n".join(lines).strip()


def _extract_story_character_context(story_dir: Path) -> dict[str, Any]:
    """Read blueprint.json (if present) and hook/opening to identify minors (<18), young/mid adults (18-54), and seniors (55+)."""
    minors: list[dict[str, str]] = []
    adults: list[dict[str, str]] = []
    seniors: list[dict[str, str]] = []
    minor_match_tokens: set[str] = {
        "child", "children", "kid", "kids", "toddler", "baby", "infant",
        "boy", "boys", "girl", "girls", "little girl", "little boy",
        "brother", "sister", "daughter", "son", "teen", "teenager",
    }
    senior_match_tokens: set[str] = {
        "grandma", "grandmother", "nana", "granny", "grandpa", "grandfather",
        "elderly", "senior", "old woman", "old man", "mother-in-law", "father-in-law",
    }
    senior_female_tokens: set[str] = {"grandma", "grandmother", "nana", "granny", "mother-in-law", "old woman"}
    senior_male_tokens: set[str] = {"grandpa", "grandfather", "father-in-law", "old man"}
    adult_female_tokens: set[str] = {"mom", "mother", "wife", "woman", "girlfriend", "mistress", "fiancee", "bride", "aunt"}
    adult_male_tokens: set[str] = {"dad", "father", "husband", "man", "boyfriend", "lover", "fiance", "groom", "uncle"}

    bp_path = story_dir / "blueprint.json"
    if bp_path.exists():
        try:
            bp = json.loads(bp_path.read_text(encoding="utf-8"))
            for ch in bp.get("characters", []) or []:
                if not isinstance(ch, dict):
                    continue
                name = str(ch.get("name") or "").strip()
                age_raw = str(ch.get("age") or "").strip()
                role = str(ch.get("role") or "").strip()
                m_age = re.search(r"\d+", age_raw)
                age_num = int(m_age.group(0)) if m_age else None
                role_low = role.lower()
                # Strip organization/job phrases that falsely contain "child"/"senior"/"boy"/"girl"
                role_clean = re.sub(
                    r"\b(?:children'?s\s+(?:foundation|hospital|charity|center|museum|ward|fund)|"
                    r"boyfriend|girlfriend|senior\s+(?:events|director|manager|partner|vice|vp|editor|analyst|consultant|associate|executive|counsel))\b",
                    " ",
                    role_low,
                )
                age_deceased = any(t in age_raw.lower() for t in ("at death", "deceased", "passed away", "late "))
                if age_num is not None:
                    is_minor = age_num < 18
                    is_senior = (not is_minor) and (not age_deceased) and (age_num >= 55)
                else:
                    is_minor = bool(re.search(r"\b(?:child|children|kid|kids|toddler|baby|infant|minor|little\s+boy|little\s+girl)\b", role_clean))
                    is_senior = (not is_minor) and (not age_deceased) and bool(
                        re.search(r"\b(?:grandmother|grandfather|grandma|grandpa|elderly|senior\s+citizen|retired|mother-in-law|father-in-law)\b", role_clean)
                    )
                first_tok = name.split()[0].lower() if name else ""
                is_female_role = any(t in role_low for t in ("wife", "mother", "woman", "female", "grandmother", "grandma", "affair partner", "lover", "detective", "attorney", "aunt", "sister")) and "husband" not in role_low
                is_male_role = any(t in role_low for t in ("husband", "father", "man", "male", "grandfather", "grandpa", "uncle", "brother")) and "wife" not in role_low

                if is_minor:
                    minors.append({"name": name, "age": age_raw, "role": role})
                    if first_tok and len(first_tok) >= 3:
                        minor_match_tokens.add(first_tok)
                    if "son" in role_low or "brother" in role_low:
                        minor_match_tokens.update({"brother", "son"})
                    if "daughter" in role_low or "sister" in role_low:
                        minor_match_tokens.update({"sister", "daughter"})
                elif is_senior:
                    seniors.append({"name": name, "age": age_raw, "role": role})
                    if first_tok and len(first_tok) >= 3:
                        senior_match_tokens.add(first_tok)
                        if is_female_role:
                            senior_female_tokens.add(first_tok)
                            adult_female_tokens.discard(first_tok)
                        if is_male_role:
                            senior_male_tokens.add(first_tok)
                            adult_male_tokens.discard(first_tok)
                    if "grandmother" in role_low or "grandma" in role_low:
                        senior_female_tokens.update({"grandma", "grandmother"})
                    if "grandfather" in role_low or "grandpa" in role_low:
                        senior_male_tokens.update({"grandpa", "grandfather"})
                else:
                    adults.append({"name": name, "age": age_raw, "role": role})
                    if is_female_role and first_tok and len(first_tok) >= 3:
                        adult_female_tokens.add(first_tok)
                    if is_male_role and first_tok and len(first_tok) >= 3:
                        adult_male_tokens.add(first_tok)
        except Exception:
            pass

    hook_cues: list[str] = []
    senior_cues: list[str] = []
    for fname in ("hook.txt", "opening.txt"):
        fpath = story_dir / fname
        if not fpath.exists():
            continue
        txt = fpath.read_text(encoding="utf-8")
        if not hook_cues:
            for m in re.finditer(
                r"\b(?:(\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen)-year-old\s+(?:daughter|son|child|girl|boy|kid)|(?:little|young)\s+(?:daughter|son|girl|boy|brother|sister|child|children|kids))\b",
                txt,
                flags=re.IGNORECASE,
            ):
                cue = m.group(0).strip()
                if cue.lower() not in {c.lower() for c in hook_cues}:
                    hook_cues.append(cue)
        if not senior_cues:
            for m in re.finditer(
                r"\b(?:(?:[5-9]\d)-year-old\s+(?:mother|father|grandmother|grandfather|woman|man|mother-in-law|father-in-law)|(?:elderly|aging|retired|old)\s+(?:mother|father|grandmother|grandfather|grandma|grandpa|woman|man))\b",
                txt,
                flags=re.IGNORECASE,
            ):
                cue = m.group(0).strip()
                if cue.lower() not in {c.lower() for c in senior_cues}:
                    senior_cues.append(cue)
        if hook_cues and senior_cues:
            break

    return {
        "minors": minors,
        "adults": adults,
        "seniors": seniors,
        "minor_match_tokens": minor_match_tokens,
        "senior_match_tokens": senior_match_tokens,
        "senior_female_tokens": senior_female_tokens,
        "senior_male_tokens": senior_male_tokens,
        "adult_female_tokens": adult_female_tokens,
        "adult_male_tokens": adult_male_tokens,
        "hook_cues": hook_cues,
        "senior_cues": senior_cues,
    }


def _build_character_visual_rules(frame0_text: str, outfit_hint: str, char_ctx: dict[str, Any] | None) -> str:
    """Build age-safe character visual rules matching ONLY the characters appearing in Frame 0."""
    f0_low = frame0_text.lower()
    ctx = char_ctx or {}
    minors = ctx.get("minors") or []
    adults = ctx.get("adults") or []
    seniors = ctx.get("seniors") or []
    minor_tokens = ctx.get("minor_match_tokens") or {"child", "children", "kid", "daughter", "son", "brother", "sister", "boy", "girl"}
    senior_tokens = ctx.get("senior_match_tokens") or {"grandma", "grandmother", "grandpa", "grandfather", "elderly", "senior"}
    senior_f_tokens = ctx.get("senior_female_tokens") or {"grandma", "grandmother"}
    senior_m_tokens = ctx.get("senior_male_tokens") or {"grandpa", "grandfather"}
    adult_f_tokens = ctx.get("adult_female_tokens") or {"mom", "mother", "wife", "woman"}
    adult_m_tokens = ctx.get("adult_male_tokens") or {"dad", "father", "husband", "man", "uncle"}
    hook_cues = ctx.get("hook_cues") or []
    senior_cues = ctx.get("senior_cues") or []

    frame_has_minor = any(re.search(rf"\b{re.escape(tok)}\b", f0_low) for tok in minor_tokens)
    frame_has_senior = any(re.search(rf"\b{re.escape(tok)}\b", f0_low) for tok in senior_tokens)
    frame_has_senior_female = any(re.search(rf"\b{re.escape(tok)}\b", f0_low) for tok in senior_f_tokens)
    frame_has_senior_male = any(re.search(rf"\b{re.escape(tok)}\b", f0_low) for tok in senior_m_tokens)
    frame_has_young_adult_female = any(
        re.search(rf"\b{re.escape(tok)}\b", f0_low)
        for tok in (adult_f_tokens - senior_f_tokens)
    )
    adult_males_in_frame = sum(
        1 for tok in (adult_m_tokens - senior_m_tokens)
        if re.search(rf"\b{re.escape(tok)}\b", f0_low)
    )
    story_has_minors = bool(minors or hook_cues)
    story_has_seniors = bool(seniors or senior_cues)
    frame_has_two_adult_men = adult_males_in_frame >= 2 or (not frame_has_minor and not story_has_minors and not frame_has_senior_male)

    include_adult_female = frame_has_young_adult_female or (not frame_has_minor and not frame_has_senior_female)
    include_adult_male = (adult_males_in_frame >= 1) or (not frame_has_senior_male and not frame_has_minor)
    lines: list[str] = []

    if adults or minors or seniors:
        age_notes: list[str] = []
        for c in adults:
            nm = c.get("name", "")
            first = nm.split()[0].lower() if nm else ""
            if (first and re.search(rf"\b{re.escape(first)}\b", f0_low)) or (
                ("father" in c.get("role", "").lower() or "husband" in c.get("role", "").lower()) and re.search(r"\b(?:dad|father|husband)\b", f0_low)
            ) or (
                ("mother" in c.get("role", "").lower() or "wife" in c.get("role", "").lower()) and re.search(r"\b(?:mom|mother|wife)\b", f0_low)
            ):
                age_notes.append(f"{nm} (age {c.get('age') or 'adult'})")
        for c in seniors:
            nm = c.get("name", "")
            first = nm.split()[0].lower() if nm else ""
            if (first and re.search(rf"\b{re.escape(first)}\b", f0_low)) or any(
                k in f0_low for k in ("grandma", "grandmother", "grandpa", "grandfather", "mother-in-law", "father-in-law")
            ):
                age_notes.append(f"{nm} (age {c.get('age') or 'senior'} — ELDERLY/SENIOR)")
        for c in minors:
            nm = c.get("name", "")
            first = nm.split()[0].lower() if nm else ""
            r_low = c.get("role", "").lower()
            if (first and re.search(rf"\b{re.escape(first)}\b", f0_low)) or (
                ("son" in r_low or "brother" in r_low) and re.search(r"\b(?:brother|son)\b", f0_low)
            ) or (
                ("daughter" in r_low or "sister" in r_low) and re.search(r"\b(?:sister|daughter)\b", f0_low)
            ):
                age_notes.append(f"{nm} (age {c.get('age') or 'child'} — CHILD/MINOR)")
        if age_notes:
            lines.append("- STORY CHARACTER AGES IN THIS SCENE: " + "; ".join(age_notes) + ".")
    else:
        if hook_cues and frame_has_minor:
            lines.append("- STORY CHILD CUES: " + ", ".join(hook_cues[:4]) + ".")
        if senior_cues and frame_has_senior:
            lines.append("- STORY SENIOR CUES: " + ", ".join(senior_cues[:4]) + ".")

    if include_adult_female:
        scope_note = (
            " (ONLY for the young/adult female lead, NEVER for any child/daughter/minor or elderly/senior woman)"
            if (story_has_minors or frame_has_minor or story_has_seniors or frame_has_senior)
            else ""
        )
        lines.append(
            f"- Adult female lead{scope_note}: strikingly beautiful 23-year-old European woman, slim hourglass model figure, "
            f"1.72m tall, wearing a glamorous short outfit suited to the story setting (such as {outfit_hint}; "
            "tasteful PG-13 high-fashion glamour, no nudity)."
        )

    if include_adult_male:
        if frame_has_two_adult_men:
            lines.append(
                "- Adult male lead(s) ONLY (never apply adult height or build to young boys/sons or elderly men): tall, broad-shouldered 30-year-old "
                "European man/men, 1.86m tall. If TWO adult men are present, dress them distinctly so their roles are visually unmistakable "
                "(e.g., the husband in tailored suit or crisp formal dress shirt; the other man/lover in casual unbuttoned shirt or relaxed resort/evening wear)."
            )
        else:
            lines.append(
                "- Adult male lead (ONLY for the single younger adult man/husband — e.g., Dad; there is ONLY ONE younger adult man in this scene, "
                "NEVER render Brother/son or an elderly grandfather as a 30-year-old man): tall, broad-shouldered 30-year-old European man, 1.86m tall, in dress shirt/suit."
            )

    if frame_has_senior or story_has_seniors:
        senior_summary = "; ".join(
            f"{s['name']} (age {s['age'] or 'senior'})" for s in seniors
        ) or (", ".join(senior_cues[:4]) if senior_cues else "any elderly/senior parent or grandparent in the scene")
        lines.append(
            f"- ELDERLY / SENIOR CHARACTERS (STRICT AGE & MODESTY LOCK): {senior_summary}. "
            "Strictly depict every senior/elderly character at their exact mature age (natural aging lines, silver/gray hair, mature posture), "
            "wearing dignified, modest, age-appropriate attire (e.g., tailored cardigan, blazer, collared shirt, trousers, or classic modest dress). "
            "NEVER make elderly characters look 20–30 years old and NEVER put senior women in mini skirts, camisoles, or revealing outfits."
        )

    if frame_has_minor or story_has_minors:
        minor_summary = "; ".join(
            f"{m['name']} (age {m['age'] or 'child'})" for m in minors
        ) or (", ".join(hook_cues[:4]) if hook_cues else "any child/son/daughter/minor in the scene")
        lines.append(
            f"- CHILDREN / MINORS (STRICT AGE & MODESTY LOCK): {minor_summary}. "
            "Strictly depict every child/minor at their exact young childhood age, small child height, and youthful facial features, "
            "wearing modest, wholesome, age-appropriate everyday children's clothes (e.g., casual t-shirt, sweater, jeans, or modest kids' outfit). "
            "NEVER depict children as adults, teenagers, or models, and NEVER put minors in mini skirts, camisoles, cocktail dresses, or revealing outfits."
        )

    return "\n".join(lines)


SPY_PROXIMITY_RE = re.compile(
    r"\b(?:distant\s+(?:balcony|house|window|figure)|roadside\s+mailboxes|self-directed|unaware|"
    r"watching\s+from|watches?\s+from|silently\s+watching|half-closed\s+door|through\s+the\s+(?:crack|doorway)|"
    r"upper\s+balcony|trees?\s+concealing|dark\s+edge\s+of\s+the\s+driveway|"
    r"eavesdrop\w*|telephoto\s+voyeur|blurred\s+back-of-head|hiding\s+behind)\b",
    re.IGNORECASE,
)

COVERT_DEPTH_GUARD = (
    "\n\nTELEPHOTO VOYEUR DEPTH, SILHOUETTE & CROSS-AXIS GAZE LOCK (HIGHEST SPATIAL PRIORITY):\n"
    "- Shoot with a 120mm-135mm telephoto lens at wide aperture (f/1.8) for EXTREME shallow depth-of-field separation.\n"
    "- FOREGROUND OBSERVER: Occupies ONLY 16-22% of a lower corner as a DARK, HEAVILY OUT-OF-FOCUS (strong bokeh blur) "
    "PURE BACK-OF-HEAD AND ONE SHOULDER SILHOUETTE behind dark foreground cover (blurred fence post / tree trunk / foliage / dark wooden door slab). "
    "STRICTLY ZERO PERCENT of the observer's face, cheek, jaw, or mouth is visible at Frame 0 (seen strictly from behind the back of their dark head) "
    "so the video model can NEVER route distant speakers' lip-sync onto the hidden observer.\n"
    "- SPEAKING TARGETS (e.g., couple on lit second-story balcony, or two people talking inside a lit kitchen/room): "
    "RAZOR-SHARP FOCUS, brightly and warmly illuminated, occupying 28-36% of total frame height so their faces, expressions, and talking gestures are crisp.\n"
    "- CROSS-AXIS FACE-TO-FACE STAGING (ANTI-GAZE-LEAK): Position the two unaware speaking targets rotated 70°-85° TOWARD EACH OTHER "
    "(near-profile / three-quarter face-to-face across the horizontal left-right axis, perpendicular to the observer's line of sight). "
    "NEVER line them up side-by-side with chests and faces opened straight toward the camera/foreground, and NEVER let their eyes look toward the foreground, hallway, doorway, staircase, or camera lens.\n"
    "- Heavy dark blurred foreground cover (30-40% of frame edges) MUST visually signal secret telephoto spying from afar — "
    "NEVER put the observer in sharp focus and NEVER place both planes at the same focus distance."
)


SOLID_DOOR_RE = re.compile(
    r"\b(?:solid\s+opaque|zero\s+glass\s+panes|concealed\s+behind\s+the\s+closed|nothing\s+(?:and\s+nobody\s+)?inside\s+is\s+visible|"
    r"behind\s+the\s+closed\s+(?:front\s+)?door)\b",
    re.IGNORECASE,
)

SOLID_DOOR_GUARD = (
    "\n\nSOLID OPAQUE DOOR LOCK (ZERO GLASS SPOILERS AT FRAME 0):\n"
    "- The closed front/interior door MUST be a 100% SOLID OPAQUE heavy dark-wood paneled door with STRICTLY ZERO glass panes, "
    "ZERO translucent glass inserts, ZERO windows, and ZERO glass sidelights beside the frame.\n"
    "- STRICTLY NOBODY and NOTHING inside behind the closed door may be visible in Frame 0 — the entire doorway surface is completely solid opaque wood."
)

OPENING_DOOR_RE = re.compile(
    r"\b(?:door\s+(?:swings?\s+(?:wide\s+)?open|opens?\s+wide|pushes?\s+(?:the\s+)?(?:front\s+)?door)|"
    r"pushes?\s+(?:the\s+)?(?:front\s+|single-leaf\s+)?door\s+(?:wide\s+)?(?:open|wider))\b",
    re.IGNORECASE,
)

UNCROPPED_DOOR_GUARD = (
    "\n\nFULL UNCROPPED DOORFRAME LOCK (FRAME 0):\n"
    "- Keep 100% of the ENTIRE opening doorframe (both left and right door jambs, top header, fixed hinge, and door handle) "
    "FULLY VISIBLE and UNCROPPED inside the rear middle-ground — NEVER crop an opening door half off the left or right border of the image."
)


def build_prompt_from_script(
    idx: str,
    script_text: str,
    cfg: dict[str, Any],
    outfit_hint: str,
    char_ctx: dict[str, Any] | None = None,
) -> str:
    """Build a Frame-0 9:16 image prompt directly from script_XX.txt Frame-0 blueprint and config.json template."""
    img_cfg = cfg.get("topai_image", {})
    template = str(img_cfg.get("prompt_template") or DEFAULT_SCRIPT_IMAGE_TEMPLATE)
    frame0_text = extract_frame0_blueprint(script_text)
    char_rules = _build_character_visual_rules(frame0_text, outfit_hint, char_ctx)
    prompt = template.format(
        index=idx,
        outfit_hint=outfit_hint,
        character_visual_rules=char_rules,
        script_text=frame0_text,
    )
    if SPY_PROXIMITY_RE.search(frame0_text) or SPY_PROXIMITY_RE.search(script_text):
        prompt = prompt + COVERT_DEPTH_GUARD
    if SOLID_DOOR_RE.search(frame0_text) or SOLID_DOOR_RE.search(script_text):
        prompt = prompt + SOLID_DOOR_GUARD
    if OPENING_DOOR_RE.search(script_text):
        prompt = prompt + UNCROPPED_DOOR_GUARD
    return prompt


def load_prompts(
    story_dir: Path,
    cfg: dict[str, Any] | None = None,
    *,
    from_scripts: bool = False,
    suffix: str = "",
) -> dict[str, str]:
    """Load prompts from image_prompts.json / image_prompt_XX.txt, or build from script_XX<suffix>.txt."""
    active_cfg = cfg or pm.load_config()
    scripts_dir = story_dir / "scripts"
    prompts: dict[str, str] = {}
    char_ctx = _extract_story_character_context(story_dir)

    json_path = scripts_dir / "image_prompts.json"
    from_dedicated_json = False
    if not from_scripts and not suffix and json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if "image_prompts" in data and isinstance(data["image_prompts"], dict):
                data = data["image_prompts"]
            for k, v in data.items():
                mk = re.search(r"(\d{1,2})", str(k))
                if mk and str(v).strip():
                    prompts[f"{int(mk.group(1)):02d}"] = str(v).strip()
        elif isinstance(data, list):
            for idx, item in enumerate(data, start=1):
                if isinstance(item, dict):
                    k = str(item.get("index", idx)).zfill(2)
                    prompts[k] = str(item["prompt"]).strip()
                else:
                    prompts[f"{idx:02d}"] = str(item).strip()
        if prompts:
            from_dedicated_json = True

    img_cfg = active_cfg.get("topai_image", {})
    outfit_pool = list(img_cfg.get("outfit_pool") or DEFAULT_OUTFIT_POOL)
    rng = random.Random(f"{story_dir.name}{suffix}")
    shuffled_outfits = list(outfit_pool)
    rng.shuffle(shuffled_outfits)

    final_audit_prompts: dict[str, str] = {}
    st_path = story_dir / "state.json"
    story_hook_tags: set[str] = set()
    if st_path.exists():
        try:
            st_obj = json.loads(st_path.read_text(encoding="utf-8"))
            if isinstance(st_obj.get("hook_tags"), list):
                story_hook_tags = {str(t).strip().upper() for t in st_obj["hook_tags"] if str(t).strip()}
        except Exception:
            pass
    is_covert_story = bool(story_hook_tags & {"COVERT_PA1", "COVERT_PA2"})

    for i in range(1, 11):
        k = f"{i:02d}"
        script_file = scripts_dir / f"script_{k}{suffix}.txt"
        script_txt = script_file.read_text(encoding="utf-8") if script_file.exists() else ""
        txt = scripts_dir / f"image_prompt_{k}{suffix}.txt"
        if not from_scripts and k not in prompts and txt.exists():
            prompts[k] = txt.read_text(encoding="utf-8").strip()
        if k in prompts:
            # Lightweight spatial safety guards ONLY when dedicated prompt omitted them
            p_cur = prompts[k]
            p_low = p_cur.lower()
            # Avoid stacking a 2nd blurred foreground observer onto a close 50mm 2-shot that already places the observer visibly in focus
            has_visible_close_twoshot = bool(re.search(r"\b(?:50mm|intimate\s+two-shot|two-shot)\b", p_low)) and ("silhouette" not in p_low)
            if (is_covert_story or SPY_PROXIMITY_RE.search(p_cur) or SPY_PROXIMITY_RE.search(script_txt)) and "back-of-head" not in p_low and "bokeh" not in p_low:
                if has_visible_close_twoshot and is_covert_story:
                    # Rewrite conflicting close 2-shot cues so SV3 renders ONE telephoto observer silhouette, not 2 men
                    p_cur = re.sub(r"\b50mm\s+prime\b", "135mm f/1.8 telephoto lens", p_cur, flags=re.I)
                    p_cur = re.sub(r"\bintimate\s+two-shot\b", "deep telephoto covert shot", p_cur, flags=re.I)
                    p_cur = p_cur + COVERT_DEPTH_GUARD + "\n- CRITICAL: Render ONLY ONE hidden observer (pure dark blurred back-of-head silhouette in lower corner) — NEVER draw a second visible man standing inside the room or doorway."
                elif not has_visible_close_twoshot:
                    p_cur = p_cur + COVERT_DEPTH_GUARD
            if (SOLID_DOOR_RE.search(p_cur) or SOLID_DOOR_RE.search(script_txt)) and "zero glass" not in p_low and "solid opaque" not in p_low:
                p_cur = p_cur + SOLID_DOOR_GUARD
            if OPENING_DOOR_RE.search(script_txt) and "uncropped" not in p_low and "both left and right" not in p_low:
                p_cur = p_cur + UNCROPPED_DOOR_GUARD
            if "no nudity" not in p_low and "pg-13" not in p_low and any(
                tok in p_low for tok in ("mini dress", "mini skirt", "mini shorts", "camisole", "cocktail dress", "bodycon")
            ):
                p_cur = p_cur.rstrip().rstrip(".") + ", tasteful PG-13 high-fashion glamour, no nudity."
            prompts[k] = p_cur
            final_audit_prompts[k] = p_cur
            continue
        if script_txt:
            outfit_hint = shuffled_outfits[(i - 1) % len(shuffled_outfits)]
            built = build_prompt_from_script(
                k,
                script_txt,
                active_cfg,
                outfit_hint,
                char_ctx=char_ctx,
            )
            prompts[k] = built
            final_audit_prompts[k] = built

    if final_audit_prompts:
        prompt_out = f"topai_image_prompts{suffix}.json"
        (scripts_dir / prompt_out).write_text(
            json.dumps(final_audit_prompts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return prompts


def _build_topai_image_payload(model_id: str, server_id: str, prompt: str, aspect_ratio: str = "9:16") -> dict[str, Any]:
    if model_id.startswith("gpt-image-2.6-pro") or model_id.startswith("gpt-image-2.5-pro") or model_id == "gpt-image-2-pro":
        return {
            "model": model_id,
            "server": server_id or "sv3",
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "n": "1",
        }
    if server_id == "sv66" or model_id in ("gpt-image-2-6-5", "gpt-image-2-6-sunburst", "gpt-image-2-6-flare"):
        return {
            "model": model_id,
            "server": server_id or "sv66",
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "resolution": "goc",
            "quality": "high",
        }
    if server_id == "sv71" or model_id.endswith("-net"):
        return {
            "model": model_id,
            "server": server_id or "sv71",
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "resolution": "2k",
        }
    if model_id.startswith("gpt-image-"):
        return {
            "model": model_id,
            "server": server_id or "sv7",
            "prompt": prompt,
            "size": "1024x1536" if aspect_ratio == "9:16" else "1024x1024",
            "n": "1",
        }
    if model_id == "gemini-image":
        return {
            "model": model_id,
            "server": server_id or "sv7",
            "prompt": prompt,
            "size": aspect_ratio,
            "n": "1",
        }
    return {
        "model": model_id,
        "server": server_id or "sv4",
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
    }


def _soften_safety_prompt(prompt: str) -> str:
    """Soften outfit phrasing only if a safety filter rejects a frame prompt."""
    softened = re.sub(
        r"\bmicro mini dress\b|\bsleek slit bodycon mini dress\b|\bhalter cutout mini dress\b|\bsexy preppy\b|\bsexy schoolgirl\b",
        "chic tasteful knee-length cocktail dress",
        prompt,
        flags=re.IGNORECASE,
    )
    softened = re.sub(
        r"\btailored mini shorts and silk spaghetti-strap camisole\b|\bshort mini skirt and fitted top\b|\bflared mini skirt and cropped fitted top\b|\bglamorous spaghetti-strap satin mini dress\b|\boff-shoulder satin mini dress\b|\bglamorous sweetheart-neck satin mini dress\b",
        "tasteful tailored blouse and knee-length skirt",
        softened,
        flags=re.IGNORECASE,
    )
    return softened


_TOPAI_MODELS_LOCK = threading.Lock()
_TOPAI_MODELS_CACHE: list[dict[str, Any]] | None = None
_TOPAI_MODELS_AT: float = 0.0


def _get_topai_models_cached(api_key: str, ttl_sec: float = 60.0) -> list[dict[str, Any]]:
    global _TOPAI_MODELS_CACHE, _TOPAI_MODELS_AT
    now = time.monotonic()
    with _TOPAI_MODELS_LOCK:
        if _TOPAI_MODELS_CACHE is not None and (now - _TOPAI_MODELS_AT) < ttl_sec:
            return _TOPAI_MODELS_CACHE
    try:
        models = topai_api.sync_models(api_key, attempts=2)
    except Exception:
        with _TOPAI_MODELS_LOCK:
            return _TOPAI_MODELS_CACHE or []
    with _TOPAI_MODELS_LOCK:
        _TOPAI_MODELS_CACHE = models
        _TOPAI_MODELS_AT = time.monotonic()
        return models


def _is_image_model_healthy(model: dict[str, Any] | None) -> bool:
    if not (
        model
        and model.get("enabled")
        and not model.get("maintenance")
        and model.get("server_status") in ("healthy", "active", None)
    ):
        return False
    # NOTE: SV3 (gpt-image-2.6-pro*) stays in 'queued' until 'succeeded' and reports processing=0;
    # do NOT reject it on (processing==0 and waiting>=3). Only reject if explicitly disabled/maintenance.
    return True


def generate_via_topai(
    api_key: str,
    prompt: str,
    out_path: Path,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a 9:16 PNG via TopAI image API using config.json SV3 chain (waits & retries if SV3 is busy/errored)."""
    active_cfg = cfg or pm.load_config()
    img_cfg = active_cfg.get("topai_image", {})
    aspect_ratio = str(img_cfg.get("aspect_ratio", "9:16"))
    queued_max_wait = int(img_cfg.get("queued_max_wait_seconds", 180))
    wait_retry_sec = max(5, int(img_cfg.get("wait_retry_interval_seconds", 45)))
    wait_max_rounds = max(1, int(img_cfg.get("wait_max_rounds", 20)))
    base_chain = img_cfg.get("model_chain") or [
        {"model": "gpt-image-2.6-pro", "server": "sv3"},
        {"model": "gpt-image-2.6-pro/image-2", "server": "sv3"},
        {"model": "gpt-image-2.6-pro/image", "server": "sv3"},
        {"model": "gpt-image-2-6-sunburst", "server": "sv66"},
        {"model": "gpt-image-2-6-sunburst-net", "server": "sv71"},
    ]

    last_err: str | None = None
    for round_idx in range(wait_max_rounds):
        chain = list(base_chain)
        models = _get_topai_models_cached(api_key, ttl_sec=0.0 if round_idx > 0 else 60.0)
        if models:
            by_id = {str(m.get("id")): m for m in models if isinstance(m, dict) and m.get("id")}
            healthy_chain = [spec for spec in chain if _is_image_model_healthy(by_id.get(str(spec["model"])))]
            if healthy_chain:
                chain = healthy_chain

        # Phase A: Try ORIGINAL prompt across ALL models in chain first (SV3 -> SV3/image-2 -> SV3/image -> SV66 -> SV71).
        # Phase B: ONLY if a safety/policy rejection occurred and ALL models rejected the original prompt,
        #          soften outfit phrasing and retry the chain in basic priority order.
        saw_safety_reject = False
        prompt_passes: list[tuple[bool, str]] = [(False, prompt)]
        pass_idx = 0
        while pass_idx < len(prompt_passes):
            is_softened, current_prompt = prompt_passes[pass_idx]
            pass_idx += 1
            for spec in chain:
                mid = str(spec["model"])
                srv = str(spec.get("server", "sv3"))
                payload = _build_topai_image_payload(mid, srv, current_prompt, aspect_ratio=aspect_ratio)
                try:
                    r = requests.post(
                        f"{BASE_URL}/v1/generations",
                        headers=topai_api.headers(
                            api_key,
                            {"Content-Type": "application/json", "Idempotency-Key": f"img-{uuid.uuid4()}"},
                        ),
                        json=payload,
                        timeout=30,
                    )
                    if r.status_code >= 400:
                        last_err = f"{mid} HTTP {r.status_code}: {r.text}"
                        if topai_api._is_key_balance_or_rate_error(last_err):
                            raise RuntimeError(f"TopAI key balance/rate error: {last_err}")
                        if any(
                            k in r.text.lower()
                            for k in ("safety", "policy", "moderation", "nsfw", "vi phạm", "chính sách an toàn")
                        ):
                            saw_safety_reject = True
                        continue
                    gen = r.json()
                    gen_id = gen.get("id")
                    t_start = time.time()
                    deadline = t_start + 360
                    queued_deadline = t_start + queued_max_wait
                    uncancellable_dispatched = False
                    while gen.get("status") in ("queued", "processing", "pending", None):
                        now_t = time.time()
                        if now_t > deadline:
                            c_res = topai_api.try_cancel_generation(api_key, str(gen_id))
                            if c_res.get("gen") and c_res["gen"].get("status") == "succeeded":
                                gen = c_res["gen"]
                                break
                            raise TimeoutError(f"Image job {gen_id} timed out ({c_res.get('message')})")
                        if gen.get("status") in ("queued", "pending", None) and not uncancellable_dispatched and now_t > queued_deadline:
                            c_res = topai_api.try_cancel_generation(api_key, str(gen_id))
                            if c_res.get("gen") and c_res["gen"].get("status") == "succeeded":
                                gen = c_res["gen"]
                                break
                            if c_res.get("cancelled"):
                                raise TimeoutError(f"Image job {gen_id} stalled in queued status for >{queued_max_wait}s -> cancelled & refunded")
                            if c_res.get("already_dispatched"):
                                uncancellable_dispatched = True
                                if c_res.get("gen"):
                                    gen = c_res["gen"]
                                continue
                            raise TimeoutError(f"Image job {gen_id} stalled in queued status for >{queued_max_wait}s ({c_res.get('message')})")
                        time.sleep(4)
                        pr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=topai_api.headers(api_key), timeout=30)
                        if pr.status_code >= 500:
                            continue
                        pr.raise_for_status()
                        gen = pr.json()

                    if gen.get("status") != "succeeded":
                        err_txt = str(gen.get("error") or "")
                        last_err = f"{mid} status={gen.get('status')}: {err_txt}"
                        if any(
                            k in err_txt.lower()
                            for k in ("safety", "policy", "moderation", "nsfw", "vi phạm", "chính sách an toàn")
                        ):
                            saw_safety_reject = True
                        continue

                    files = gen.get("output", {}).get("files", [])
                    urls = [f.get("url") for f in files if f.get("url")]
                    if not urls:
                        last_err = f"{mid} returned no file URLs"
                        continue

                    dl = requests.get(urls[0], timeout=60)
                    dl.raise_for_status()
                    w, h = save_png_9_16(dl.content, out_path)
                    res_meta = {"model": mid, "server": srv, "cost": gen.get("cost"), "id": gen_id, "size": f"{w}x{h}"}
                    if is_softened:
                        res_meta["softened"] = True
                    return res_meta
                except Exception as exc:
                    last_err = f"{mid}: {exc}"
                    if topai_api._is_key_balance_or_rate_error(str(exc)):
                        raise
                    continue

            if not is_softened and saw_safety_reject:
                softened = _soften_safety_prompt(prompt)
                if softened != prompt:
                    prompt_passes.append((True, softened))

        if round_idx < wait_max_rounds - 1:
            print(
                f"[image_gen] SV3/SV66/SV71 attempts failed ({last_err}); waiting {wait_retry_sec}s before retry round "
                f"{round_idx + 2}/{wait_max_rounds}...",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(wait_retry_sec)

    raise RuntimeError(f"All TopAI image models failed after {wait_max_rounds} rounds: {last_err}")


def load_openai_api_keys(story_id: str | None = None) -> list[str]:
    """Load all configured OpenAI API keys rotated by story_id (env + config.local.json + config.json)."""
    keys: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and not s.startswith("YOUR_") and s not in keys:
            keys.append(s)

    env_multi = os.environ.get("OPENAI_API_KEYS", "").strip()
    if env_multi:
        for item in env_multi.split(","):
            _add(item)
    _add(os.environ.get("OPENAI_API_KEY", ""))
    local_cfg_path = SCRIPT_DIR.parent / "config.local.json"
    if local_cfg_path.exists():
        data = json.loads(local_cfg_path.read_text(encoding="utf-8"))
        for item in data.get("openai_api_keys", []) or []:
            _add(item)
        _add(data.get("openai_api_key", ""))
    cfg = pm.load_config()
    for item in cfg.get("openai", {}).get("api_keys", []) or []:
        _add(item)
    _add(cfg.get("openai", {}).get("api_key", ""))
    if not keys:
        raise RuntimeError("Missing OpenAI API key (set OPENAI_API_KEY or openai_api_key/openai_api_keys in config.local.json).")
    if story_id and len(keys) > 1:
        m = re.search(r"(\d+)$", str(story_id))
        if m:
            off = int(m.group(1)) % len(keys)
            keys = keys[off:] + keys[:off]
    return keys


def load_openai_api_key(story_id: str | None = None) -> str:
    """Load primary OpenAI API key (rotated by story_id when multiple keys are configured)."""
    return load_openai_api_keys(story_id)[0]


def generate_via_openai(prompt: str, out_path: Path, api_key: str | None = None) -> dict[str, Any]:
    """Generate a 9:16-compatible portrait PNG via OpenAI Images API."""
    key = api_key or load_openai_api_key()
    openai_cfg = pm.load_config().get("openai", {})
    base_url = str(openai_cfg.get("base_url", "https://api.openai.com/v1")).rstrip("/")
    model = str(openai_cfg.get("image_model", "gpt-image-2.6-sunburst"))
    size = str(openai_cfg.get("image_size", "1024x1536"))
    quality = str(openai_cfg.get("image_quality", "high"))

    r = requests.post(
        f"{base_url}/images/generations",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "prompt": prompt, "size": size, "quality": quality, "n": 1},
        timeout=120,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"OpenAI Images API HTTP {r.status_code}: {r.text}")
    item = r.json()["data"][0]
    if "b64_json" in item:
        raw = base64.b64decode(item["b64_json"])
    else:
        dl = requests.get(item["url"], timeout=60)
        dl.raise_for_status()
        raw = dl.content
    w, h = save_png_9_16(raw, out_path)
    return {"model": model, "quality": quality, "size": f"{w}x{h}"}


def check_images_status(images_dir: Path, suffix: str = "") -> list[str]:
    """Return list of frame indices ('01'..'10') that fail validators."""
    cfg = pm.load_config()["validation"]
    target_ratio = cfg["image_aspect_target"]
    tol = cfg["image_aspect_tolerance"]
    max_hamming = cfg["image_duplicate_max_hamming"]

    bad: list[str] = []
    hashes: list[tuple[str, int]] = []
    for i in range(1, 11):
        k = f"{i:02d}"
        path = images_dir / f"frame_{k}{suffix}.png"
        if not path.exists() or path.stat().st_size == 0:
            bad.append(k)
            continue
        try:
            with Image.open(path) as im:
                w, h = im.size
                ratio = w / h if h else 0.0
                if h < 512 or w >= h or abs(ratio - target_ratio) > tol:
                    bad.append(k)
                    continue
                dhash = validators.compute_dhash(im)
                if any(validators.hamming_distance(dhash, ph) <= max_hamming for _, ph in hashes):
                    bad.append(k)
                    continue
                hashes.append((k, dhash))
        except Exception:
            bad.append(k)
    return bad


def _run_frame0_vision_gate(
    images_dir: Path,
    targets: list[str],
    prompts: dict[str, str],
    story_dir: Path,
    cfg: dict[str, Any],
    *,
    suffix: str = "",
) -> dict[str, Any]:
    """A1: Lightweight 2-call Vision Gate inspecting 10 Frame-0 images (2 strips of 5) BEFORE video rendering."""
    from PIL import ImageDraw

    oa = cfg.get("openai", {})
    base_url = str(oa.get("base_url") or "").rstrip("/")
    model = str(oa.get("audit_model") or oa.get("default_model") or "gpt-6.2-sol")
    api_keys: list[str] = []
    try:
        api_keys = load_openai_api_keys(story_dir.parent.name if story_dir.name == "DATA" else story_dir.name)
    except Exception:
        return {"ok": True, "skipped": True, "reason": "missing_openai_key", "failed_frames": []}
    if not base_url or not api_keys:
        return {"ok": True, "skipped": True, "reason": "missing_openai_cfg", "failed_frames": []}

    hook_tags: list[str] = ["STANDARD"]
    st_p = story_dir / "state.json"
    if st_p.exists():
        try:
            st = json.loads(st_p.read_text(encoding="utf-8"))
            if isinstance(st.get("hook_tags"), list) and st["hook_tags"]:
                hook_tags = [str(t).strip().upper() for t in st["hook_tags"] if str(t).strip()]
        except Exception:
            pass

    gate_dir = images_dir / "_vision_gate"
    gate_dir.mkdir(parents=True, exist_ok=True)
    existing_targets = [k for k in targets if (images_dir / f"frame_{k}{suffix}.png").exists()]
    if not existing_targets:
        return {"ok": True, "skipped": True, "reason": "no_images", "failed_frames": []}

    batches = [existing_targets[i : i + 5] for i in range(0, len(existing_targets), 5)]
    failed: dict[str, dict[str, str]] = {}
    batch_reports: list[dict[str, Any]] = []

    for bi, batch in enumerate(batches, start=1):
        tw, th = 320, 568
        gap = 8
        canvas = Image.new("RGB", (tw * len(batch) + gap * max(0, len(batch) - 1), th), (0, 0, 0))
        for col_i, k in enumerate(batch):
            im = Image.open(images_dir / f"frame_{k}{suffix}.png").convert("RGB").resize((tw, th))
            d = ImageDraw.Draw(im)
            d.rectangle([0, 0, 120, 32], fill=(0, 0, 0))
            d.text((8, 7), f"FRAME #{k}", fill=(255, 255, 0))
            canvas.paste(im, (col_i * (tw + gap), 0))
        strip_path = gate_dir / f"gate_strip_{bi}{suffix}.jpg"
        canvas.save(strip_path, quality=86)
        b64 = base64.b64encode(strip_path.read_bytes()).decode("ascii")

        brief_lines: list[str] = []
        for k in batch:
            sa_snippet = ""
            sp_f = story_dir / "scripts" / f"script_{k}{suffix}.txt"
            if sp_f.exists():
                m_sa = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", sp_f.read_text(encoding="utf-8"), re.S | re.I)
                if m_sa:
                    sa_snippet = f" | SCRIPT SCENE ANCHOR: {re.sub(r'\s+', ' ', m_sa.group(1)).strip()[:180]}"
            brief_lines.append(f"- #{k}: {prompts.get(k, '')[:240]}{sa_snippet}")
        brief = "\n".join(brief_lines)
        prompt = (
            f"You are a strict Frame-0 Quality Gate checking {len(batch)} vertical 9:16 opening photographs "
            f"BEFORE expensive video rendering. Active hook tags: {hook_tags}.\n"
            f"Intended Frame-0 summaries:\n{brief}\n\n"
            "Flag ONLY SEVERE visible blockers that will ruin the 15s video:\n"
            "1) Minor/child (<18) rendered as an adult/teenager or in revealing outfit.\n"
            "2) Elderly/senior (55+) rendered as a 20-30yo young model.\n"
            "3) Character staring directly into the camera lens.\n"
            "4) Severe broken car seating/window clipping, glass front door or ajar/peeking door spoiling hidden people at Frame 0 (for DOOR_REVEAL), "
            "missing background big screen (for BIG_SCREEN), missing dark blurred back-of-head foreground silhouette OR duplicate observer (both blurred silhouette AND sharp standing man in room) OR unaware single target standing front-facing straight toward the doorway/camera instead of rotated 85-100 degrees sideways in profile (for COVERT_PA1/PA2), "
            "or glaring bright white phone screen aimed straight at camera lens (for PHONE_PROOF).\n"
            "5) Severe anatomy deformity (extra hands/limbs), split-screen/collage, or gibberish overlay text.\n"
            "6) Unnatural, fused, extra-fingered, or stiffly distorted hand grabbing/holding another character's arm or shoulder.\n"
            "7) Wrong character gender, age, or count vs SCRIPT SCENE ANCHOR (e.g., two men or a young child drawn when SCRIPT SCENE ANCHOR requires an adult woman + man).\n"
            "Do NOT flag minor stylistic variations. Return STRICT JSON ONLY:\n"
            '{"results": [{"frame": "01", "status": "OK|SEVERE", "reason": "<short reason>", "fix": "<1 concise visual fix instruction if SEVERE else empty>"}]}'
        )
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
            "max_tokens": 500,
        }
        try:
            r = None
            last_vg_exc: Exception | None = None
            for vg_key in api_keys:
                try:
                    resp = requests.post(
                        f"{base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {vg_key}", "Content-Type": "application/json"},
                        json=payload,
                        timeout=60,
                    )
                    if resp.status_code in (401, 402, 403, 429) or resp.status_code >= 500:
                        last_vg_exc = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                        continue
                    resp.raise_for_status()
                    r = resp
                    break
                except Exception as k_exc:
                    last_vg_exc = k_exc
                    continue
            if r is None:
                raise last_vg_exc or RuntimeError("Vision gate request failed on all OpenAI keys")
            txt = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            parsed = json.loads(m.group(0)) if m else {"results": []}
            batch_reports.append({"batch": bi, "frames": batch, "raw": parsed})
            for item in parsed.get("results") or []:
                fk = str(item.get("frame") or "").strip().lstrip("#").zfill(2)
                if fk in batch and str(item.get("status") or "").upper() == "SEVERE":
                    failed[fk] = {
                        "reason": str(item.get("reason") or "severe_frame0_defect")[:160],
                        "fix": str(item.get("fix") or "Fix the severe visual defect strictly matching the prompt.")[:200],
                    }
        except Exception as exc:
            batch_reports.append({"batch": bi, "frames": batch, "error": str(exc)[:160]})

    gate_out = {
        "ok": len(failed) == 0,
        "hook_tags": hook_tags,
        "checked_count": len(existing_targets),
        "failed_frames": sorted(failed.keys()),
        "failures": failed,
        "batches": batch_reports,
    }
    (story_dir / f"frame0_vision_gate{suffix}.json").write_text(
        json.dumps(gate_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return gate_out


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    manifest = pm.load_manifest(runs_dir)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    images_dir = story_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    entry = next((s for s in manifest.get("stories", []) if s["story_id"] == args.story_id), None)
    export_dir = Path(entry["export_dir"]) if entry and entry.get("export_dir") else None

    suffix = str(getattr(args, "suffix", "") or "")
    prompts = load_prompts(story_dir, cfg, from_scripts=bool(getattr(args, "from_scripts", False)), suffix=suffix)
    if not prompts:
        print(json.dumps({"error": f"No script_XX{suffix}.txt or image_prompts.json found in scripts/"}))
        return 1

    max_retries = int(cfg["validation"].get("max_image_retries", 3))
    targets = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]
    generated: dict[str, Any] = {}

    provider = args.provider
    if provider == "auto":
        provider = str(cfg.get("topai_image", {}).get("default_provider", "topai")).lower()
    openai_key: str | None = None
    topai_keys: list[str] = []
    if provider in ("openai", "auto"):
        try:
            openai_key = load_openai_api_key()
        except Exception:
            if provider == "openai":
                raise
    if provider in ("topai", "auto"):
        topai_keys = topai_api.load_api_keys()

    m_sid = re.search(r"(\d+)$", str(args.story_id))
    story_num = int(m_sid.group(1)) if m_sid else 0

    def _topai_keys_for_frame(k_idx: str) -> list[str]:
        if len(topai_keys) <= 1:
            return topai_keys
        try:
            f_num = int(k_idx)
        except ValueError:
            f_num = 0
        offset = (story_num + f_num) % len(topai_keys)
        return topai_keys[offset:] + topai_keys[:offset]

    def _run_topai_multi(k_idx: str, p_text: str, dest: Path) -> dict[str, Any]:
        if not topai_keys:
            raise RuntimeError("Missing TopAI API key for image generation.")
        last_exc: Exception | None = None
        for tk in _topai_keys_for_frame(k_idx):
            try:
                return generate_via_topai(tk, p_text, dest, cfg=cfg)
            except Exception as exc:
                last_exc = exc
                if topai_api._is_key_balance_or_rate_error(str(exc)):
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    use_topai_fallback = (
        provider == "auto"
        and str(cfg.get("openai", {}).get("image_provider_fallback", "topai")).lower() == "topai"
    )
    openai_blocked = False
    max_workers = max(
        1,
        min(
            int(args.workers if getattr(args, "workers", None) is not None else cfg.get("topai_image", {}).get("parallel_workers", 6)),
            10,
        ),
    )

    def _gen_single(k_idx: str, p_text: str, dest: Path) -> dict[str, Any]:
        nonlocal openai_blocked
        if provider == "topai" or (openai_blocked and use_topai_fallback):
            return _run_topai_multi(k_idx, p_text, dest)
        if openai_key is not None and not openai_blocked:
            try:
                return generate_via_openai(p_text, dest, api_key=openai_key)
            except Exception as exc:
                err_low = str(exc).lower()
                if use_topai_fallback and topai_keys and (
                    "credit_balance_exhausted" in err_low
                    or "insufficient_quota" in err_low
                    or "http 429" in err_low
                ):
                    openai_blocked = True
                    return _run_topai_multi(k_idx, p_text, dest)
                raise
        if use_topai_fallback and topai_keys:
            return _run_topai_multi(k_idx, p_text, dest)
        raise RuntimeError("No usable image provider available.")

    todo = [
        k for k in targets
        if not (images_dir / f"frame_{k}{suffix}.png").exists() or args.force
    ]
    if todo:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(todo))) as pool:
            futs = {}
            for k in todo:
                p_txt = prompts.get(k)
                if not p_txt:
                    generated[k] = {"error": f"Missing prompt for {k}"}
                    continue
                futs[pool.submit(_gen_single, k, p_txt, images_dir / f"frame_{k}{suffix}.png")] = k
            for fut in as_completed(futs):
                k = futs[fut]
                try:
                    generated[k] = fut.result()
                except Exception as exc:
                    generated[k] = {"error": str(exc)}

    for retry in range(1, max_retries + 1):
        bad = [k for k in check_images_status(images_dir, suffix=suffix) if k in targets]
        if not bad:
            break
        for k in bad:
            prompt = prompts.get(k, "")
            if not prompt:
                continue
            varied_prompt = f"{prompt}\nDistinct camera angle variation #{retry}, unique foreground framing and lighting contrast."
            try:
                generated[k] = _gen_single(k, varied_prompt, images_dir / f"frame_{k}{suffix}.png")
            except Exception as exc:
                generated[k] = {"error": str(exc)}

    # A1: Frame-0 Vision Gate (2 lightweight calls for 10 images) -> auto-regen ONLY SEVERE frames BEFORE video rendering
    if bool(cfg.get("topai_image", {}).get("vision_gate_enabled", True)):
        vg_max = max(0, int(cfg.get("topai_image", {}).get("vision_gate_max_retries", 1)))
        gate_res = _run_frame0_vision_gate(images_dir, targets, prompts, story_dir, cfg, suffix=suffix)
        for vg_try in range(1, vg_max + 1):
            vg_bad = gate_res.get("failed_frames") or []
            if not vg_bad:
                break
            failures = gate_res.get("failures") or {}
            with ThreadPoolExecutor(max_workers=min(max_workers, len(vg_bad))) as pool:
                vg_futs = {}
                for k in vg_bad:
                    base_p = prompts.get(k, "")
                    if not base_p:
                        continue
                    fix_note = str((failures.get(k) or {}).get("fix") or "")
                    fixed_p = f"CRITICAL VISUAL FIX: {fix_note}\n\n{base_p}" if fix_note else base_p
                    vg_futs[pool.submit(_gen_single, k, fixed_p, images_dir / f"frame_{k}{suffix}.png")] = k
                for fut in as_completed(vg_futs):
                    k = vg_futs[fut]
                    try:
                        generated[k] = fut.result()
                    except Exception as exc:
                        generated[k] = {"error": str(exc)}
            gate_res = _run_frame0_vision_gate(images_dir, vg_bad, prompts, story_dir, cfg, suffix=suffix)

    remaining_bad = [k for k in check_images_status(images_dir, suffix=suffix) if k in targets]
    if export_dir is not None and bool(cfg.get("export", {}).get("export_images_folder", True)):
        if suffix:
            import shutil
            imagine_dir = export_dir / str(cfg.get("export", {}).get("images_subdir", "imagine"))
            image_prefix = str(cfg.get("export", {}).get("image_prefix", "Script "))
            imagine_dir.mkdir(parents=True, exist_ok=True)
            for k in targets:
                src = images_dir / f"frame_{k}{suffix}.png"
                if src.exists():
                    shutil.copy2(src, imagine_dir / f"{image_prefix}{k}{suffix}.png")
        else:
            pm.sync_images_to_export(cfg, story_dir, export_dir)
    print(
        json.dumps(
            {
                "ok": len(remaining_bad) == 0,
                "story_id": args.story_id,
                "provider": args.provider,
                "generated": generated,
                "remaining_issues": remaining_bad,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not remaining_bad else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Generate 10 Frame-0 9:16 images for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--story-id", required=True)
    g.add_argument("--provider", choices=["topai", "auto", "openai"], default="topai")
    g.add_argument("--workers", type=int, default=None, help="Parallel TopAI image workers (default 6)")
    g.add_argument("--from-scripts", action="store_true", help="Always build prompts from scripts/script_XX.txt")
    g.add_argument("--suffix", default="", help="Optional filename suffix e.g. '-ver 2'")
    g.add_argument("--indices", nargs="*")
    g.add_argument("--force", action="store_true")
    g.set_defaults(func=cmd_generate)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
