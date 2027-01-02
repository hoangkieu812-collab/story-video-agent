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
    check(132 in (batch.get("h3_priority_rows") or []), "row 132 in batch.h3_priority_rows")
    check(batch.get("h3_emergency_fallback_after_muse_exhausted") is True, "h3_emergency_fallback_after_muse_exhausted == True")
    check(batch.get("image_soften_retry_on_policy") is False, "image_soften_retry_on_policy == False")
    check(batch.get("strict_flowsmuse_first_attempt") is True, "strict_flowsmuse_first_attempt == True")
    mode15 = (topai.get("modes") or {}).get("15s", {})
    chain_ids = [str(m.get("model") or "") for m in (mode15.get("model_chain") or [])]
    check(mode15.get("load_balance_primary_tiers") == 1, "topai.modes.15s.load_balance_primary_tiers == 1")
    check(mode15.get("cross_model_fallback_before_prompt_adjust") is False, "topai.modes.15s.cross_model_fallback_before_prompt_adjust == False")
    check("muse-video-8" in chain_ids, "topai.modes.15s.model_chain includes muse-video-8 (SV59)")
    check("muse-video-7" not in chain_ids and "muse-video-hd" not in chain_ids, "SV58 / SV58-HD removed from model_chain")
    check(topai.get("auto_bgm_mix") is True, "topai.auto_bgm_mix == True")
    check(topai.get("intense_clip_indices") == ["01", "02", "03"], "topai.intense_clip_indices == ['01','02','03']")
    row_int = topai.get("row_intense_clip_indices") or {}
    check(row_int.get("120") == ["01", "02", "03", "06", "07", "08", "09", "10"], "topai.row_intense_clip_indices['120'] locked for 5 PA A + 5 PA C intense")
    check((CUSTOM_DIR / "row_120.md").exists(), "custom_hooks/row_120.md exists")
    excel_txt = (SCRIPT_DIR / "export_review_excel.py").read_text(encoding="utf-8")
    check('"STT Hook"' in excel_txt and '"Row Sheet"' not in excel_txt, "export_review_excel.py uses 'STT Hook' for Column C")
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

    # Benchmark F: #151 / Row 132 (caught in bed with lover -> RISK_CAUGHT_IN_BED_H3)
    h151 = "I always thought my husband was too weak for intimacy. When he came home early and found me lying in bed with another man, I smirked."
    r151 = hook_classifier.classify_hook(h151, row_index=132)
    check("RISK_CAUGHT_IN_BED_H3" in r151["risks"], "Classifier flags RISK_CAUGHT_IN_BED_H3 on #151")
    check(hook_classifier.is_bed_bare_shoulders_image_prompt("seated under a sheet beside Ryan; both have bare shoulders visible."), "Detects bed+bare-shoulders Frame-0 image prompt")

    # Negative Benchmark G: figurative 'sleeping with' hooks must NOT trigger RISK_CAUGHT_IN_BED_H3
    neg_hooks = [
        ("hook_9", "My wife thought she had already hung up when I heard her giggle and say to another man, That fool has no idea I'm sleeping with you."),
        ("hook_97", "I apologized and spent months sleeping with my back to her."),
        ("hook_163", "I'm not sleeping with you until you apologize to him, my wife announced loudly in the middle of the party."),
        ("hook_21", "I didn't think I was doing anything wrong by sleeping with a few other men just to gain experience."),
    ]
    for label, txt in neg_hooks:
        check(not hook_classifier.is_caught_in_bed_affair_hook(txt), f"Negative check: {label} does NOT trigger RISK_CAUGHT_IN_BED_H3")


def test_6_batch_runner_h3_fallback_wiring() -> None:
    print("\n6. batch_runner.py & topai_api.py streamlined 3-step fallback wiring")
    br_txt = (SCRIPT_DIR / "batch_runner.py").read_text(encoding="utf-8")
    check("def _escalate_to_h3" in br_txt and br_txt.count("self._escalate_to_h3(") >= 4, "batch_runner.py routes terminal Muse/TopAI failures through _escalate_to_h3")
    check("strict_flowsmuse_first_attempt" in br_txt, "batch_runner.py enforces strict_flowsmuse_first_attempt wait gate")
    check("mgmuse_exhausted" in br_txt and "_disable_mgmuse_locked" in br_txt, "batch_runner.py auto-disables MGMUSE on quota exhaustion")
    check("flowsmuse_waiting_recovery" in br_txt and "_probe_flowsmuse_recovery" in br_txt, "batch_runner.py probes MuseFlows recovery and pauses queue")
    ta_txt = (SCRIPT_DIR / "topai_api.py").read_text(encoding="utf-8")
    check('"768x1344"' in ta_txt, "topai_api.py _quick_auto_heal_check accepts H3 SV33 768x1344 resolution")
    check('provider == "h3_sv33"' in ta_txt, "topai_api.py supports provider='h3_sv33'")


def test_7_modular_skills_and_ledgers_integrity() -> None:
    print("\n7. Modular domain skills, 4 permanent ledgers & novel_learned_rules.json runtime injection")
    skills_root = SKILL_DIR.parent
    required_skills = [
        "story-video-pipeline",
        "hook-script-visual",
        "write-novel",
        "audit-novel",
        "video-render-qa",
        "pipeline-ops",
    ]
    for sk in required_skills:
        p = skills_root / sk / "SKILL.md"
        check(p.exists() and p.stat().st_size > 200, f"Skill '{sk}/SKILL.md' exists and non-empty")

    required_ledgers = [
        "HOOK_PLAYBOOK_AND_BUG_LEDGER.md",
        "NOVEL_PLAYBOOK_AND_BUG_LEDGER.md",
        "VIDEO_PROVIDER_AND_QA_LEDGER.md",
        "OPS_CMS_EXCEL_LEDGER.md",
    ]
    for lg in required_ledgers:
        p = REFS_DIR / lg
        check(p.exists() and p.stat().st_size > 500, f"Ledger '{lg}' exists and non-empty")

    nlr_path = REFS_DIR / "novel_learned_rules.json"
    check(nlr_path.exists(), "novel_learned_rules.json exists")
    if nlr_path.exists():
        nlr = json.loads(nlr_path.read_text(encoding="utf-8"))
        for key in ("blueprint_rules", "chapter_rules", "audit_watch_rules"):
            check(isinstance(nlr.get(key), list) and len(nlr.get(key)) >= 4, f"novel_learned_rules.{key} has >=4 rules")

    import openai_content as oc
    bp_prompt = oc._build_blueprint_prompt("Jake confronted my wife.", "Hook text.", 8, story_seed="test_seed")
    check("<LEARNED_NOVEL_RULES>" in bp_prompt and "[N-01" in bp_prompt, "openai_content._build_blueprint_prompt injects <LEARNED_NOVEL_RULES>")
    check("<ASSIGNED_NEW_CHARACTER_NAME_POOL>" in bp_prompt, "openai_content._build_blueprint_prompt injects <ASSIGNED_NEW_CHARACTER_NAME_POOL>")


def test_8_novel_audit_and_qa_gates_museum() -> None:
    print("\n8. Novel/Audit regression museum, circuit breakers & qa_gate.py wiring")
    import openai_content as oc

    # 8a: Copy-paste 8-gram opening (N-07) + Sleepy ending (N-03) + POV flip (N-06) + low dialogue + missing THE END
    filler_fp = "I watched the hallway carefully as my pulse pounded against my ribs and I held my breath beside the door. " * 25
    filler_3p = "He walked across the cold stone lobby toward the elevator doors without speaking to anyone standing near the desk. " * 25
    ch1_bad = "CHAPTER 1:THE FIRST NIGHT\n" + filler_fp + "I turned off the light and fell asleep quietly waiting for morning.\n"
    ch2_bad = "CHAPTER 2:THE NEXT MOVE\nI turned off the light and fell asleep quietly waiting for morning. " + filler_3p
    novel_bad = f"{ch1_bad}\n\n{ch2_bad}"
    det_bad = oc._run_deterministic_novel_checks(novel_bad, {}, ch_min=2000, ch_max=2800)
    bad_cats = {f.get("category") for f in (det_bad.get("flags") or [])}
    check("weak_ending_pattern" in bad_cats, "Novel forensics catches sleepy/waiting-for-morning ending (N-03)")
    check("copy_paste_opening" in bad_cats, "Novel forensics catches verbatim 8-gram copy-paste opening (N-07)")
    check("low_dialogue" in bad_cats, "Novel forensics catches <30% low-dialogue prose wall")
    check("missing_the_end" in bad_cats, "Novel forensics catches missing 'THE END' in final chapter")

    # Check POV flip detection with majority 1st-person (2 of 3 chapters)
    novel_pov = (
        "CHAPTER 1:ONE\n" + filler_fp + 'I said "Stop right there!"\n\n'
        "CHAPTER 2:TWO\n" + filler_3p + 'He said "Leave now."\n\n'
        "CHAPTER 3:THREE\n" + filler_fp + 'I told her "We are done." THE END\n'
    )
    det_pov = oc._run_deterministic_novel_checks(novel_pov, {}, ch_min=2000, ch_max=2800)
    check(any(f.get("category") == "pov_flip" and f.get("chapter") == "Ch 2" for f in det_pov.get("flags", [])), "Novel forensics catches abrupt 1st->3rd POV flip (N-06)")

    # 8b: Name pool excludes banned attractors and differs across stories (N-08)
    banned = {"Daniel", "Claire", "Evan", "Nora", "Elena", "Mercer", "Bennett", "Tessa", "Caleb", "Hale", "Vance"}
    p1 = oc._sample_blueprint_name_pool("museum_a", "Jake spoke.")
    p2 = oc._sample_blueprint_name_pool("museum_b", "Jake spoke.")
    flat1 = set(p1["male_first"] + p1["female_first"] + p1["surnames"])
    check(not (flat1 & banned), "Blueprint name pool contains zero banned attractors (N-08)")
    check(p1 != p2, "Blueprint name pool varies deterministically by story_id")

    # 8c: Circuit breakers config, batch_runner.py wiring & qa_gate.py subcommands
    cfg = json.loads((SKILL_DIR / "config.json").read_text(encoding="utf-8"))
    cb = cfg.get("circuit_breakers", {})
    check(cb.get("max_billed_tokens_per_story") == 300000, "circuit_breakers.max_billed_tokens_per_story == 300000")
    check(cb.get("max_attempts_per_clip") == 4, "circuit_breakers.max_attempts_per_clip == 4")
    check(cb.get("min_free_disk_gb") == 5.0, "circuit_breakers.min_free_disk_gb == 5.0")
    check(cb.get("post_flight_default_pool") == 195 and cb.get("post_flight_default_sample") == 5, "post_flight defaults locked at 5/195")

    br_txt = (SCRIPT_DIR / "batch_runner.py").read_text(encoding="utf-8")
    check("originally_h3_priority" in br_txt, "batch_runner.py excludes originally_h3_priority from unexpected-H3 breaker")
    check("quarantine.json" in br_txt and "_record_quarantine" in br_txt, "batch_runner.py quarantines retry storms to quarantine.json")
    check("_check_export_disk_free_gb" in br_txt, "batch_runner.py enforces export disk-space circuit breaker")

    qg_path = SCRIPT_DIR / "qa_gate.py"
    check(qg_path.exists(), "qa_gate.py exists")
    if qg_path.exists():
        qg_txt = qg_path.read_text(encoding="utf-8")
        check("post-flight" in qg_txt and "canary" in qg_txt and "--list" in qg_txt, "qa_gate.py exposes post-flight, canary, and --list")

    ch_manifest = REFS_DIR / "canary_hooks" / "manifest.json"
    check(ch_manifest.exists(), "references/canary_hooks/manifest.json exists")
    if ch_manifest.exists():
        ch_data = json.loads(ch_manifest.read_text(encoding="utf-8"))
        hooks = ch_data.get("hooks") or []
        check(len(hooks) == 5, f"canary_hooks contains exactly 5 Golden hooks (got {len(hooks)})")
        all_files_ok = all(
            (REFS_DIR / "canary_hooks" / str(h.get("dir") or "") / "opening.txt").exists()
            and (REFS_DIR / "canary_hooks" / str(h.get("dir") or "") / "hook.txt").exists()
            and (REFS_DIR / "canary_hooks" / str(h.get("dir") or "") / "opening.txt").stat().st_size > 500
            and (REFS_DIR / "canary_hooks" / str(h.get("dir") or "") / "hook.txt").stat().st_size > 500
            for h in hooks
        )
        check(all_files_ok, "All 5 Golden Canary hooks have non-empty opening.txt and hook.txt")

    # 8d: Self-maintenance skills (meditate-ledgers, ruminate-batch) & Vietnamese COMMANDS_CHEATSHEET.md
    repo_root = SKILL_DIR.parent.parent.parent
    for s_name in ("meditate-ledgers", "ruminate-batch"):
        s_md = repo_root / ".agents" / "skills" / s_name / "SKILL.md"
        check(s_md.exists(), f".agents/skills/{s_name}/SKILL.md exists")
        if s_md.exists():
            s_txt = s_md.read_text(encoding="utf-8")
            has_fm = s_txt.startswith("---") and f"name: {s_name}" in s_txt and "description:" in s_txt
            check(has_fm, f"{s_name}/SKILL.md has valid YAML frontmatter (name + description)")
    cs_path = repo_root / "COMMANDS_CHEATSHEET.md"
    check(cs_path.exists(), "COMMANDS_CHEATSHEET.md exists at repo root")


def main() -> int:
    test_1_py_compile_all_scripts()
    test_2_config_and_tag_rules_integrity()
    test_3_custom_hooks_parsing()
    test_4_validators_regression_guards()
    test_5_hook_classifier_benchmarks()
    test_6_batch_runner_h3_fallback_wiring()
    test_7_modular_skills_and_ledgers_integrity()
    test_8_novel_audit_and_qa_gates_museum()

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
