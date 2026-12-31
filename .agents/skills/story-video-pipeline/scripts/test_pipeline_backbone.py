"""Automated Backbone & Regression Test Suite for Story-Video Pipeline.

Run after ANY prompt, config, tag, custom_hook, or Python script change:
    .venv\\Scripts\\python.exe .agents\\skills\\story-video-pipeline\\scripts\\test_pipeline_backbone.py
"""

from __future__ import annotations

import json
import py_compile
import re
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
REFS_DIR = SKILL_DIR / "references"
CUSTOM_DIR = REFS_DIR / "custom_hooks"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import validators
import hook_classifier
import audio_bgm

FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"  [PASS] {msg}")
    else:
        print(f"  [FAIL] {msg}")
        FAILURES.append(msg)


def test_1_py_compile_all_scripts() -> None:
    print("\n1. Syntax check (py_compile) all pipeline Python scripts")
    py_files = sorted(SCRIPT_DIR.glob("*.py"))
    for pf in py_files:
        try:
            py_compile.compile(str(pf), doraise=True)
            check(True, f"py_compile {pf.name}")
        except Exception as exc:
            check(False, f"py_compile {pf.name}: {exc}")


def test_2_config_and_tag_rules_integrity() -> None:
    print("\n2. config.json, hook_tag_rules.json, BGM assets & Backbone doc integrity")
    cfg = json.loads((SKILL_DIR / "config.json").read_text(encoding="utf-8"))
    batch = cfg.get("batch", {})
    topai = cfg.get("topai", {})
    val = cfg.get("validation", {})

    check(72 in (batch.get("h3_priority_rows") or []), "row 72 in batch.h3_priority_rows")
    check(batch.get("h3_emergency_fallback_after_muse_exhausted") is True, "h3_emergency_fallback_after_muse_exhausted == True")
    check(batch.get("image_soften_retry_on_policy") is True, "image_soften_retry_on_policy == True")
    check(topai.get("auto_bgm_mix") is True, "topai.auto_bgm_mix == True")
    check(topai.get("intense_clip_indices") == ["01", "02", "03"], "topai.intense_clip_indices == ['01','02','03']")
    check(val.get("require_identical_cliffhanger") is False, "validation.require_identical_cliffhanger == False")

    tag_rules = json.loads((REFS_DIR / "hook_tag_rules.json").read_text(encoding="utf-8"))
    tags_obj = tag_rules.get("tags", {})
    for req_tag in ("COVERT_PA2", "COVERT_PA1", "SHOULDER_TOUCH", "DOOR_REVEAL", "BIG_SCREEN", "PHONE_PROOF", "PHONE_CALL", "CAR_SCENE", "CHILD_MINOR", "SENIOR", "INNER_VO"):
        check(req_tag in tags_obj and tags_obj[req_tag].get("video_rules") and tags_obj[req_tag].get("image_rules"), f"tag '{req_tag}' has video_rules & image_rules")

    # Verify COVERT exemption is present on PHONE_CALL so there is zero conflict
    pc_img = " ".join(tags_obj["PHONE_CALL"]["image_rules"]).lower()
    check("covert_pa1" in pc_img or "covert" in pc_img, "PHONE_CALL explicitly exempts COVERT_PA1/PA2 spying scenes")

    # Verify anti-choking note on SHOULDER_TOUCH
    st_vid = " ".join(tags_obj["SHOULDER_TOUCH"]["video_rules"]).lower()
    check("deltoid" in st_vid and "neck" in st_vid, "SHOULDER_TOUCH has outer-deltoid & anti-neck-grab/anti-choking lock")

    # Verify BGM tracks exist
    bgm_dir = SKILL_DIR / "assets" / "bgm"
    wavs = list(bgm_dir.glob("*.wav")) if bgm_dir.exists() else []
    check(len(wavs) >= 5, f"assets/bgm has {len(wavs)} WAV tracks (>=5)")
    check((REFS_DIR / "HOOK_PLAYBOOK_AND_BUG_LEDGER.md").exists(), "HOOK_PLAYBOOK_AND_BUG_LEDGER.md exists")


def test_3_custom_hooks_parsing() -> None:
    print("\n3. All references/custom_hooks/row_*.md parse cleanly")
    files = sorted(CUSTOM_DIR.glob("*.md"))
    check(len(files) >= 10, f"Found {len(files)} custom_hooks/*.md files")
    for f in files:
        txt = f.read_text(encoding="utf-8")
        has_v = bool(re.search(r"```video_rules\s*(.*?)```", txt, re.S))
        has_i = bool(re.search(r"```image_rules\s*(.*?)```", txt, re.S))
        check(has_v and has_i, f"{f.name} contains both ```video_rules``` and ```image_rules```")


def test_4_validators_regression_guards() -> None:
    print("\n4. validators.py unit tests (old + 4 new deterministic guards)")
    # 4a: Open-door knock conflict
    bad_knock = (
        "SCRIPT 01\nThe characters' appearances must be taken from original photographs.\n\n"
        "SCENE ANCHOR:\nOutside the open front door, Caleb stands RIGHT facing Megan LEFT.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n\n00.00–03.00s\nCaleb's fist lowers after the last pound.\n"
        "Caleb → Megan:\n(Clear MALE voice)\n\"He knows what you said.\""
    )
    check(bool(validators.check_open_door_knock_conflict(bad_knock)), "Catches open-door knock conflict (#985)")

    good_door = bad_knock.replace("Caleb's fist lowers after the last pound.", "Caleb holds his ground at the threshold.")
    check(not validators.check_open_door_knock_conflict(good_door), "Allows clean open-door stance")

    # 4b: Car departure / teleport
    bad_car = (
        "SCENE ANCHOR:\nOutside their townhouse driveway beside Marcus's parked sedan, Rachel faces Daniel.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n\n06.00–10.00s\nRachel opens the door; the sedan pulls away. Cut to Daniel alone in the kitchen, answering his phone."
    )
    car_iss = validators.check_car_teleport_or_drive_away(bad_car)
    check(len(car_iss) == 2, f"Catches BOTH car drive-away and kitchen teleport (#990): got {len(car_iss)}")

    good_car = (
        "SCENE ANCHOR:\nOutside their townhouse driveway beside Marcus's parked sedan, Rachel faces Daniel.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n\n06.00–10.00s\nRachel steps back beside the open door while Daniel reads a text on his phone."
    )
    check(not validators.check_car_teleport_or_drive_away(good_car), "Allows single-location parked-car clip (#990-new)")

    # 4c: Solo 1-man phone call (blocked) vs COVERT & Glamorous Female Rooftop (allowed)
    bad_solo_man = (
        "SCENE ANCHOR:\nPhillip stands in the LEFT FOREGROUND of his home office, facing RIGHT with a black smartphone at his ear. His mouth is closed.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n"
    )
    check(bool(validators.check_solo_man_phone_call(bad_solo_man)), "Catches 1-person solo man office phone call (#988/#989 old)")

    good_female_rooftop = (
        "SCENE ANCHOR:\nOn a Miami rooftop cocktail lounge, Vanessa stands CENTER FOREGROUND with a sealed envelope and a smartphone already at her right ear; four blurred guests sit at staggered rear tables.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n"
    )
    check(not validators.check_solo_man_phone_call(good_female_rooftop), "Allows female rooftop phone call with guests (#988-new)")

    good_covert = (
        "SCENE ANCHOR:\nIn a dim kitchen at night, Claire stands RIGHT in strict side profile with a smartphone at her ear; Daniel hides behind the wall in lower LEFT foreground as a dark blurred silhouette.\n\n"
        "15-SECOND PERFORMANCE AND DIALOGUE:\n"
    )
    check(not validators.check_solo_man_phone_call(good_covert), "Exempts COVERT_PA2 spying phone scene (#228)")

    # 4d: Image prompt guards (daybed + vague 'lies RIGHT foreground')
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "image_prompts.json").write_text(json.dumps({
            "01": "One vertical 9:16 photorealistic cinematic photograph on a Hawaii beach beside a cabana daybed with two European leads looking at each other, bright warm sunlight, crisp realism, no watermark.",
            "02": "One vertical 9:16 photorealistic cinematic photograph on a Charlotte backyard patio beneath white string lights. Ryan stands LEFT foreground, Claire stands CENTER, Daniel lies RIGHT foreground looking toward them, mouths closed, bright exposure.",
            "03": "One vertical 9:16 photorealistic cinematic photograph on a Charlotte backyard patio beneath white string lights. Ryan stands LEFT foreground, Claire stands CENTER, Daniel kneels on one knee directly on the bare stone patio floor at RIGHT foreground, palm braced on the stones, zero chairs, mouths closed.",
        }), encoding="utf-8")
        bad_imgs = validators.validate_image_prompts_file(d, ["01", "02", "03"])
        by_idx = {b["index"]: " ".join(b["issues"]).lower() for b in bad_imgs}
        check("01" in by_idx and "daybed" in by_idx["01"], "Catches banned 'daybed' in image_prompts.json")
        check("02" in by_idx and "lies" in by_idx["02"], "Catches vague 'lies RIGHT foreground' (#992 armchair bug)")
        check("03" not in by_idx, "Allows one-knee bare-ground posture (#992-new PA1)")


def test_5_hook_classifier_benchmarks() -> None:
    print("\n5. hook_classifier.py benchmark accuracy on key hooks")
    # Benchmark A: #86 (backstory eavesdrop + morning door reveal -> DOOR_REVEAL, NOT COVERT_PA2)
    h86 = "At 2:00 a.m., I heard my wife whisper something to another man. The next morning in the kitchen I confronted her. A key clicked in the front door, the door swung open and a man stepped into the doorway and looked directly at me."
    r86 = hook_classifier.classify_hook(h86, row_index=71, current_tags=["DOOR_REVEAL", "COVERT_PA2"])
    check("DOOR_REVEAL" in r86["recommended_tags"] and "COVERT_PA2" not in r86["recommended_tags"], "Classifier marks #86 as DOOR_REVEAL (drops backstory COVERT_PA2)")
    check(any(c["code"] == "COVERT_AND_DOOR_REVEAL_CLASH" for c in r86["conflicts"]), "Classifier catches COVERT+DOOR_REVEAL clash")

    # Benchmark B: #120 (SHOULDER_TOUCH + PHONE_PROOF)
    h120 = "I kissed another man in the club. At 2:38 a.m. my husband sent me a photo with one message on my phone. Right then someone placed a hand on my shoulder from behind."
    r120 = hook_classifier.classify_hook(h120, row_index=105)
    check("SHOULDER_TOUCH" in r120["recommended_tags"] and "PHONE_PROOF" in r120["recommended_tags"], "Classifier detects SHOULDER_TOUCH + PHONE_PROOF on #120")

    # Benchmark C: #127 (knocks down to ground -> RISK_KNOCKED_DOWN_FLOOR)
    h127 = "At our anniversary party, I clapped as my boyfriend shoved my husband to the ground. Look at my husband, he can't even get up! Then my husband stood and handed Ryan a sealed envelope."
    r127 = hook_classifier.classify_hook(h127, row_index=111)
    check("RISK_KNOCKED_DOWN_FLOOR" in r127["risks"], "Classifier flags RISK_KNOCKED_DOWN_FLOOR on #127")

    # Benchmark D: #87 (maid + blindfold -> RISK_HIGH_CTR_COSTUME_H3)
    h87 = "I came home early and found my wife dressed as a French maid wearing a blindfold surrounded by three men."
    r87 = hook_classifier.classify_hook(h87, row_index=72)
    check("RISK_HIGH_CTR_COSTUME_H3" in r87["risks"], "Classifier flags RISK_HIGH_CTR_COSTUME_H3 on #87")

    # Benchmark E: #220 (pure covert behind sliding glass door -> COVERT_PA1 + PHONE_CALL)
    h220 = "My wife was pregnant. I stopped behind the sliding glass door, grocery bags in hand. She whispered into her phone. A man's voice came through loudly enough for me to hear."
    r220 = hook_classifier.classify_hook(h220, row_index=173)
    check("COVERT_PA1" in r220["recommended_tags"] and "PHONE_CALL" in r220["recommended_tags"], "Classifier detects COVERT_PA1 + PHONE_CALL on #220")


def test_6_batch_runner_h3_fallback_wiring() -> None:
    print("\n6. batch_runner.py & topai_api.py fallback chain verification")
    br_txt = (SCRIPT_DIR / "batch_runner.py").read_text(encoding="utf-8")
    h3_blocks = len(re.findall(r"Final Emergency H3 SV33 Rescue", br_txt))
    check(h3_blocks == 3, f"All 3 terminal Muse failure paths escalate to H3 SV33 (found {h3_blocks}/3)")
    ta_txt = (SCRIPT_DIR / "topai_api.py").read_text(encoding="utf-8")
    check('"768x1344"' in ta_txt, "topai_api.py _quick_auto_heal_check accepts H3 SV33 768x1344 resolution")
    check('provider == "h3_sv33"' in ta_txt, "topai_api.py supports provider='h3_sv33'")


def main() -> int:
    test_1_py_compile_all_scripts()
    test_2_config_and_tag_rules_integrity()
    test_3_custom_hooks_parsing()
    test_4_validators_regression_guards()
    test_5_hook_classifier_benchmarks()
    test_6_batch_runner_h3_fallback_wiring()

    print("\n===========================================")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} test(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("ALL BACKBONE & REGRESSION TESTS PASSED (100%)!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
