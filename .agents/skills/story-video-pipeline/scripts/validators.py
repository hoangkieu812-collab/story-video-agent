"""Validators for hook, 10 video scripts, 10 Frame-0 images, and novel chapters."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_DIR / "config.json"

CTA_ENDINGS = (
    "see the full story at the link below",
    "read more at this link",
    "the rest awaits you at the link below",
    "read the next part below",
    "want to see the full story? click below",
    "the story continues here",
    "discover the rest below",
    "read more via this link",
    "the conclusion awaits you below",
    "continue following the story via this link",
    "part 2 is in the first c0mment below",
)

FORBIDDEN_APPEARANCE_WORDS = (
    "wearing",
    "short skirt",
    "mini skirt",
    "bodycon",
    "camisole",
    "high heels",
    "dress",
    "blouse",
    "swimsuit",
    "bikini",
    "blonde",
    "brunette",
    "1m72",
    "1m86",
    "1.72m",
    "1.86m",
    "european",
    "model figure",
)

FORBIDDEN_SUBTITLE_WORDS = (
    "subtitles",
    "subtitle",
    "captions",
    "caption",
    "text overlays",
    "graphics",
    "watermark",
    "watermarks",
)

FORBIDDEN_V2_STYLE_WORDS = (
    "exaggerate",
    "exaggerated",
    "exaggerately",
    "expressionless",
    "blank",
    "laughter",
    "laughing",
    "chuckle",
    "gape",
    "gaping",
    "sobbing",
    "tears",
)

FORBIDDEN_20S_EARLY_FEAR_WORDS = (
    "terrified",
    "panic",
    "dread",
    "nervous",
    "uneasy",
    "guilty",
    "discomfort",
    "flickers",
    "hesitates",
)


_MOJIBAKE_UTF8_RE = re.compile(r"(?:[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3})")

_CP1252_EXTRA_BYTES = {
    "\u20ac": 0x80, "\u201a": 0x82, "\u0192": 0x83, "\u201e": 0x84, "\u2026": 0x85,
    "\u2020": 0x86, "\u2021": 0x87, "\u02c6": 0x88, "\u2030": 0x89, "\u0160": 0x8A,
    "\u2039": 0x8B, "\u0152": 0x8C, "\u017d": 0x8E, "\u2018": 0x91, "\u2019": 0x92,
    "\u201c": 0x93, "\u201d": 0x94, "\u2022": 0x95, "\u2013": 0x96, "\u2014": 0x97,
    "\u02dc": 0x98, "\u2122": 0x99, "\u0161": 0x9A, "\u203a": 0x9B, "\u0153": 0x9C,
    "\u017e": 0x9E, "\u0178": 0x9F,
}


def _repair_cp1252_mojibake_once(text: str) -> str:
    def _to_byte(ch: str) -> int | None:
        o = ord(ch)
        if 0x80 <= o <= 0xFF:
            return o
        return _CP1252_EXTRA_BYTES.get(ch)

    res: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        b = _to_byte(text[i])
        if b is not None and 0xC2 <= b <= 0xF4:
            expected_len = 2 if b < 0xE0 else (3 if b < 0xF0 else 4)
            if i + expected_len <= n:
                seq = bytearray([b])
                ok = True
                for j in range(1, expected_len):
                    bj = _to_byte(text[i + j])
                    if bj is None or not (0x80 <= bj <= 0xBF):
                        ok = False
                        break
                    seq.append(bj)
                if ok:
                    try:
                        res.append(seq.decode("utf-8"))
                        i += expected_len
                        continue
                    except UnicodeDecodeError:
                        pass
        res.append(text[i])
        i += 1
    return "".join(res)


def repair_mojibake(text: str) -> str:
    """Repair UTF-8 byte sequences mis-decoded as Latin-1 or Windows-1252 (handles double-encoding too)."""
    if not text:
        return text

    def _decode_match(m: re.Match[str]) -> str:
        chunk = m.group(0)
        try:
            return chunk.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return chunk

    out = text
    for _ in range(2):
        prev = out
        out = _MOJIBAKE_UTF8_RE.sub(_decode_match, out)
        out = _repair_cp1252_mojibake_once(out)
        if out == prev:
            break
    return out


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def count_words(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", text))


def cmd_validate_hook(args: argparse.Namespace) -> int:
    cfg = load_config()["validation"]
    path = Path(args.path)
    if not path.exists():
        print(json.dumps({"ok": False, "error": f"File not found: {path}"}))
        return 1

    text = path.read_text(encoding="utf-8").strip()
    words = count_words(text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    long_paragraphs = []
    for idx, p in enumerate(paragraphs[:-1], start=1):
        p_low = p.lower()
        if any(cta in p_low for cta in CTA_ENDINGS):
            continue
        if re.match(r'^["“][^"”]+["”]$', p):
            continue
        sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“'])", p) if s.strip()]
        if len(sentences) > 1:
            long_paragraphs.append({"line": idx, "sentences": len(sentences), "preview": p[:80]})

    lowered_tail = "\n".join(paragraphs[-2:]).lower() if paragraphs else ""
    has_cta = any(cta in lowered_tail for cta in CTA_ENDINGS)

    issues: list[str] = []
    if words < cfg["hook_min_words"] or words > cfg["hook_max_words"]:
        issues.append(f"Word count {words} outside [{cfg['hook_min_words']}, {cfg['hook_max_words']}] (target 650-750).")
    if not has_cta:
        issues.append("Missing required closing CTA line at the end of the hook.")
    if long_paragraphs:
        issues.append(f"{len(long_paragraphs)} paragraph(s) contain more than 1 sentence.")

    result = {
        "ok": len(issues) == 0,
        "words": words,
        "paragraphs": len(paragraphs),
        "has_cta": has_cta,
        "long_paragraphs": long_paragraphs[:5],
        "issues": issues,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


PHONE_AUDIO_MARKERS = (
    "through the phone",
    "through the speaker",
    "phone speaker",
    "speakerphone",
    "on speaker",
    "over speaker",
    "on the phone",
    "via phone",
    "over the phone",
    "from the phone",
    "over the call",
    "on the call",
    "on the line",
    "incoming call",
    "voicemail",
    "voice note",
    "remote voice",
    "audible remotely",
    "phone call",
    "phone rings",
    "phone chimes",
    "phone erupts",
    "phone buzzes",
    "recording",
)

ABSENT_FRAME0_MARKERS = (
    "absent at frame 0",
    "absent from frame 0",
    "not physically present",
    "not present",
    "off-screen",
    "offscreen",
    "hidden inside",
    "outside the frame",
    "out of frame",
)


def extract_spoken_dialogue(text: str) -> str:
    """Extract spoken lines inside quotes from a script file."""
    normalized = text.replace("“", '"').replace("”", '"')
    quotes = re.findall(r'"([^"]+)"', normalized)
    return " ".join(quotes)


def extract_spoken_lines(text: str) -> list[str]:
    """Extract normalized quoted dialogue lines in order."""
    normalized = text.replace("“", '"').replace("”", '"')
    out: list[str] = []
    for q in re.findall(r'"([^"]+)"', normalized):
        cleaned = re.sub(r"\s+", " ", q.strip()).lower()
        cleaned = re.sub(r"[^\w\s']", "", cleaned).strip()
        if cleaned:
            out.append(cleaned)
    return out


def extract_final_spoken_line(text: str) -> str:
    """Extract and normalize the final quoted dialogue line (cliffhanger) of a script."""
    lines = extract_spoken_lines(text)
    return lines[-1] if lines else ""


def check_beat4_pronoun_and_gender_balance(text: str) -> list[str]:
    """Catch Beat-4 pronoun-listener contradictions (e.g., asking a male listener 'who he was') and single-gender 3-shot imbalance."""
    issues: list[str] = []
    perf_m = re.search(r"15-SECOND PERFORMANCE AND DIALOGUE\s*:\s*(.*)$", text, re.I | re.S)
    perf = perf_m.group(1) if perf_m else text
    # Extract speaker -> listener pairs + their voice gender & quote
    beat_blocks = re.findall(
        r"(?m)^\s*([A-Za-z][A-Za-z\s]{0,20}?)\s*(?:→|->)\s*([A-Za-z][A-Za-z\s]{0,20}?)\s*:\s*\n([^\n]*)\n\s*\"([^\"]+)\"",
        perf,
    )
    if not beat_blocks:
        return issues

    male_re = re.compile(r"\b(?:husband|mark|daniel|ethan|nathan|david|michael|colin|jace|marcus|ryan|evan|caleb|dylan|victor|grant|trevor|jake|brian|brent|man|groom)\b", re.I)
    female_re = re.compile(r"\b(?:wife|emily|claire|elena|lauren|rachel|paige|morgan|melissa|sara|sarah|maya|nora|natalie|layla|jessica|sophie|woman|bride)\b", re.I)

    last_spk, last_lst, last_dir, last_quote = beat_blocks[-1]
    q_low = last_quote.lower()
    lst_clean = last_lst.strip()
    if male_re.search(lst_clean) and re.search(r"\b(?:tell me who he|who he (?:was|is)|know who he)\b", q_low):
        issues.append(
            f"Beat 4 pronoun-listener contradiction: '{last_spk.strip()} → {lst_clean}' asks '{last_quote}' (uses 'he' directly to male listener '{lst_clean}'); direct Beat 4 to the female listener instead."
        )
    if female_re.search(lst_clean) and re.search(r"\b(?:tell me who she|who she (?:was|is)|know who she)\b", q_low):
        issues.append(
            f"Beat 4 pronoun-listener contradiction: '{last_spk.strip()} → {lst_clean}' asks '{last_quote}' (uses 'she' directly to female listener '{lst_clean}'); direct Beat 4 to the male listener instead."
        )

    # If both male & female characters appear in SCENE ANCHOR and 3+ beats exist, avoid 100% single-gender dialogue
    anchor_m = re.search(r"SCENE ANCHOR\s*:\s*(.*?)(?:15-SECOND PERFORMANCE|$)", text, re.I | re.S)
    anchor_txt = anchor_m.group(1) if anchor_m else ""
    if len(beat_blocks) >= 3 and male_re.search(anchor_txt) and female_re.search(anchor_txt):
        genders = set()
        for _s, _l, d_line, _q in beat_blocks:
            gm = re.search(r"\b(MALE|FEMALE)\b", d_line, re.I)
            if gm:
                genders.add(gm.group(1).upper())
        # Only flag if 3+ distinct characters in anchor AND 100% MALE across all beats (causes 2-men voice pitch confusion like test_v3_384)
        uniq_names = {b[0].strip().lower() for b in beat_blocks} | {b[1].strip().lower() for b in beat_blocks}
        if len(uniq_names) >= 3 and genders == {"MALE"}:
            issues.append(
                "3-character scene with a female lead present has 100% MALE dialogue across all beats (causes 2-men voice confusion on Muse Video 2); include at least 1 FEMALE spoken beat."
            )
    return issues


def check_vocative_listener_opener(text: str) -> list[str]:
    """Reject spoken lines starting with the listener's own name + punctuation (causes 1-word voice theft in Muse Video 2)."""
    text = repair_mojibake(text)
    normalized = text.replace("“", '"').replace("”", '"')
    m_perf = re.search(
        r"15-SECOND PERFORMANCE AND DIALOGUE:\s*(.*)$",
        normalized,
        flags=re.IGNORECASE | re.DOTALL,
    )
    perf_block = m_perf.group(1) if m_perf else normalized
    arrow_iter = list(
        re.finditer(
            r"(?m)^\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*(?:→|->)\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*:\s*$",
            perf_block,
        )
    )
    issues: list[str] = []
    generic_roles = {"wife", "husband", "mom", "dad", "mother", "father", "son", "daughter", "sister", "brother", "boss", "friend"}
    for idx, match in enumerate(arrow_iter):
        speaker = re.sub(r"\s*\([^)]*\)\s*", "", match.group(1)).strip()
        listener = re.sub(r"\s*\([^)]*\)\s*", "", match.group(2)).strip()
        # Extract candidate proper first-name token(s) of the listener (ignore generic possessives/roles)
        l_tokens = [
            tok for tok in re.findall(r"[A-Za-z]+", listener)
            if len(tok) >= 3 and tok.lower() not in generic_roles and tok.lower() not in {"the", "her", "his", "mr", "mrs", "ms", "dr"}
        ]
        if not l_tokens:
            continue
        next_start = arrow_iter[idx + 1].start() if idx + 1 < len(arrow_iter) else len(perf_block)
        beat_tail = perf_block[match.end() : next_start]
        m_quote = re.search(r'"([^"]+)"', beat_tail)
        if not m_quote:
            continue
        spoken = m_quote.group(1).strip()
        for tok in l_tokens:
            if re.match(rf"^{re.escape(tok)}\s*(?:,|\.\.\.|…|\.|—|–|-|!|\?)", spoken, flags=re.IGNORECASE):
                issues.append(
                    f"Vocative-name opener error: {speaker} → {listener} starts dialogue with listener's name '{tok}' "
                    f"in \"{spoken}\" (causes 1-word voice theft in Muse Video 2). Remove the leading name or move it mid-sentence."
                )
                break
    return issues


def check_frame0_speaker_presence(text: str) -> list[str]:
    """Ensure every non-phone speaker in 00-15s is physically present in Frame 0 (SCENE ANCHOR or CHARACTER POSITIONS AND EYELINES)."""
    text = repair_mojibake(text)
    m_pos = re.search(
        r"CHARACTER POSITIONS AND EYELINES:\s*(.*?)(?:\n\s*FIRST SPEAKER:|\Z)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m_pos:
        m_pos = re.search(
            r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND PERFORMANCE|\Z)",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
    m_perf = re.search(
        r"15-SECOND PERFORMANCE AND DIALOGUE:\s*(.*)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m_pos or not m_perf:
        return []

    pos_block = m_pos.group(1).strip()
    perf_block = m_perf.group(1)

    arrow_iter = list(
        re.finditer(
            r"(?m)^\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*(?:→|->)\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*:\s*$",
            perf_block,
        )
    )
    pos_clauses = [
        c.strip()
        for c in re.split(r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bSt)\.\s+|;\s*|\n+", pos_block)
        if c.strip()
    ]
    issues: list[str] = []
    seen_speakers: set[str] = set()

    for idx, match in enumerate(arrow_iter):
        raw_speaker = match.group(1).strip()
        speaker_clean = re.sub(r"\s*\([^)]*\)\s*", "", raw_speaker).strip()
        sp_low = speaker_clean.lower()
        if not sp_low or sp_low in {"speaker", "[speaker]", "[speaker name]"}:
            continue

        # Isolate only this line's preceding beat/action text (after previous quote) and its own parenthetical cue.
        prev_segment = perf_block[: match.start()]
        last_quote = max(prev_segment.rfind('"'), prev_segment.rfind("”"))
        last_beat = max((m.start() for m in re.finditer(r"(?m)^\s*\d{2}\.\d{2}[–-]\d{2}\.\d{2}s\b", prev_segment)), default=-1)
        ctx_start = max(last_quote + 1, last_beat, 0)
        before_ctx = perf_block[ctx_start : match.start()]

        after_segment = perf_block[match.end() :]
        m_quote = re.search(r'["“]', after_segment)
        after_ctx = after_segment[: m_quote.start()] if m_quote else after_segment[:220]

        non_quoted_ctx = (before_ctx + "\n" + raw_speaker + "\n" + after_ctx).lower()
        if any(marker in non_quoted_ctx for marker in PHONE_AUDIO_MARKERS):
            continue

        if sp_low in seen_speakers:
            continue
        seen_speakers.add(sp_low)

        if not re.search(rf"\b{re.escape(sp_low)}\b", pos_block.lower()):
            issues.append(
                f"Frame-0 presence warning: non-phone speaker '{speaker_clean}' is missing from CHARACTER POSITIONS AND EYELINES."
            )
            continue

        # Check clauses where this speaker is explicitly marked absent (e.g., "Stranger is absent at Frame 0").
        for clause in pos_clauses:
            c_low = clause.lower()
            if re.search(rf"^\s*{re.escape(sp_low)}\b", c_low) or re.search(
                rf"\b{re.escape(sp_low)}\b\s+(?:is|remains|stays)\b", c_low
            ):
                if any(abs_m in c_low for abs_m in ABSENT_FRAME0_MARKERS):
                    issues.append(
                        f"Frame-0 presence warning: non-phone speaker '{speaker_clean}' is marked absent in Frame 0 (all non-phone speakers must be visible at Frame 0)."
                    )
                    break

    return issues


_LISTENER_ROLE_TOKENS = (
    "wife",
    "husband",
    "mother",
    "mom",
    "father",
    "dad",
    "daughter",
    "son",
    "sister",
    "brother",
)

_QUOTE_ATTRIBUTION_RE = re.compile(
    r"\b(?:text|texts|texted|message|messaged|sms|letter|note|email|voicemail|recording|paper|card|says|said|wrote|writes|written|sent|read|reads|from)\b",
    re.IGNORECASE,
)

_READS_ALOUD_RE = re.compile(
    r"\bread(?:s|ing)?\s+(?:[\w'’-]+\s+){0,4}aloud\b",
    re.IGNORECASE,
)


def check_dialogue_pov_sanity(text: str) -> list[str]:
    """Detect audio-only POV/attribution clashes such as 'Nathan → Wife:' saying unattributed 'your wife'."""
    text = repair_mojibake(text)
    normalized = text.replace("“", '"').replace("”", '"')
    m_perf = re.search(
        r"15-SECOND PERFORMANCE AND DIALOGUE:\s*(.*)$",
        normalized,
        flags=re.IGNORECASE | re.DOTALL,
    )
    perf_block = m_perf.group(1) if m_perf else normalized

    arrow_iter = list(
        re.finditer(
            r"(?m)^\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*(?:→|->)\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*:\s*$",
            perf_block,
        )
    )
    issues: list[str] = []

    for idx, match in enumerate(arrow_iter):
        speaker = re.sub(r"\s*\([^)]*\)\s*", "", match.group(1)).strip()
        listener = re.sub(r"\s*\([^)]*\)\s*", "", match.group(2)).strip()
        listener_low = listener.lower()

        prev_segment = perf_block[: match.start()]
        last_quote = prev_segment.rfind('"')
        last_beat = max(
            (m.start() for m in re.finditer(r"(?m)^\s*\d{2}\.\d{2}[–-]\d{2}\.\d{2}s\b", prev_segment)),
            default=-1,
        )
        before_ctx = perf_block[max(last_quote + 1, last_beat, 0) : match.start()]

        next_start = arrow_iter[idx + 1].start() if idx + 1 < len(arrow_iter) else len(perf_block)
        beat_tail = perf_block[match.end() : next_start]
        m_quote = re.search(r'"([^"]+)"', beat_tail)
        if not m_quote:
            continue

        cue_note = beat_tail[: m_quote.start()]
        spoken = m_quote.group(1).strip()
        spoken_low = spoken.lower()
        has_attribution = bool(_QUOTE_ATTRIBUTION_RE.search(spoken_low)) or bool(
            re.search(r"['‘][^'’]{4,}['’]", spoken)
        )

        # 1) Unattributed third-party role reference matching the intended listener (e.g., Speaker → Wife: "your wife")
        matched_role = None
        for role in _LISTENER_ROLE_TOKENS:
            if re.search(rf"\b{re.escape(role)}\b", listener_low) and re.search(rf"\byour\s+{re.escape(role)}\b", spoken_low):
                matched_role = role
                break

        if matched_role and not has_attribution:
            issues.append(
                f"POV/attribution error: {speaker} → {listener} speaks unattributed 'your {matched_role}' in \"{spoken}\". "
                "Convert to second person ('you') or add spoken lead-in attribution inside quotes."
            )
            continue

        # 2) Stage direction explicitly states reading verbatim aloud, yet spoken text has no attribution framing
        if _READS_ALOUD_RE.search(before_ctx + "\n" + cue_note) and not has_attribution:
            issues.append(
                f"Quote-attribution error: {speaker} → {listener} direction says 'reads aloud', "
                f"but spoken line \"{spoken}\" has no lead-in attribution inside quotes."
            )

    return issues


def strip_spoken_dialogue(text: str) -> str:
    """Remove quoted spoken lines so appearance rules only check stage/camera directions."""
    normalized = text.replace("“", '"').replace("”", '"')
    return re.sub(r'"[^"]*"', " ", normalized)


_COVERT_SCENE_RE = re.compile(
    r"\b(?:telephoto\s+voyeur|back-of-head|eavesdrop\w*|silently\s+watching|"
    r"watching\s+from|watches?\s+from|hidden\s+observer|hiding\s+behind|unaware)\b",
    re.IGNORECASE,
)

_COVERT_GAZE_LEAK_RE = re.compile(
    r"\b(?:glances?|looks?|looking|flicks?|checks?|checking|peers?|peering|darts?|shifts?\s+(?:her|his|their)?\s*(?:eyes?|gaze))\b"
    r"[^.\n;]{0,35}\b(?:(?:toward|towards|at|to|into|over\s+at)\s+)?(?:the\s+)?"
    r"(?:hallway|doorway|staircase|stairs|landing|silhouette|foreground|observer|camera)\b",
    re.IGNORECASE,
)

_NEGATED_GAZE_PREFIX_RE = re.compile(
    r"\b(?:never|not|without|avoid\w*|refus\w*|don't|doesn't|does\s+not|do\s+not)\s*$",
    re.IGNORECASE,
)


def check_covert_gaze_leak(text: str) -> list[str]:
    """PA-B validator: reject covert/eavesdrop stage directions that tell unaware speakers to glance toward the observer/hallway/staircase."""
    if not _COVERT_SCENE_RE.search(text):
        return []
    m_perf = re.search(r"15-SECOND PERFORMANCE AND DIALOGUE:\s*(.*)$", text, flags=re.IGNORECASE | re.DOTALL)
    perf_block = strip_spoken_dialogue(m_perf.group(1) if m_perf else text)
    issues: list[str] = []
    for m in _COVERT_GAZE_LEAK_RE.finditer(perf_block):
        prefix = perf_block[max(0, m.start() - 32) : m.start()]
        if _NEGATED_GAZE_PREFIX_RE.search(prefix):
            continue
        snippet = m.group(0).strip()
        issues.append(
            f"Covert gaze-leak error (PA-B): stage direction \"{snippet}\" directs an unaware speaker's gaze toward "
            "the foreground/hallway/staircase/observer. Redirect the eye-shift downward (wineglass/countertop/drawer) or keep eyes locked on their conversation partner."
        )
    return issues


def check_frozen_background_crowd(text: str) -> list[str]:
    """Flag video-script cues that freeze background guests/crowd into wax-statue stillness."""
    non_spoken = strip_spoken_dialogue(text)
    issues: list[str] = []
    freeze_re = re.compile(
        r"\b(?:"
        r"(?:background\s+)?(?:guests?|diners?|witnesses?|bystanders?|onlookers?|crowd)\s+"
        r"(?:(?:remain|stay|fall|turn|stand|sit|hold|become)s?\s+(?:completely\s+|utterly\s+|dead\s+|eerily\s+)?(?:frozen|still|motionless|immobile)|freezes?\b)"
        r"|(?:guests?|diners?|witnesses?|bystanders?|crowd)\s+frozen\s+behind"
        r"|the\s+(?:entire\s+)?(?:crowd|room)\s+freezes?\b"
        r")",
        re.IGNORECASE,
    )
    m = freeze_re.search(non_spoken)
    if m:
        issues.append(
            f"Background crowd freeze cue detected ('{m.group(0)}'): Muse Video 2 will turn background guests into lifeless statues. "
            "Remove freeze phrasing and instead give blurred background guests a subtle head turn or uneasy glance in 00.00-06.00s."
        )
    return issues


def check_open_door_knock_conflict(text: str) -> list[str]:
    """Flag 'fist lowers after last pound/knock' in Beat 1 when Frame-0 door is already open (causes hallucinated knock SFX)."""
    m_sa = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", text, re.S | re.I)
    sa_txt = (m_sa.group(1) if m_sa else "").lower()
    if not re.search(r"\bopen\s+(?:front\s+|dark\s+|wooden\s+|heavy\s+)?door(?:way)?\b", sa_txt):
        return []
    m_b1 = re.search(r"00\.00[–-]03\.00s(.*?)(?:03\.00|\Z)", text, re.S)
    b1_non_spoken = strip_spoken_dialogue(m_b1.group(1) if m_b1 else "").lower()
    m_k = re.search(r"\b(?:last\s+pound|final\s+knock|after\s+(?:the\s+)?(?:knock|pound)|fist\s+(?:lowers|drops)\s+after)\b", b1_non_spoken)
    if m_k:
        return [
            f"Open-door knock conflict ('{m_k.group(0)}'): Frame 0 already shows an open door, yet Beat 1 mentions knocking/pounding "
            "(causes Muse Video 2 to hallucinate door-knocking audio). Replace with grounded doorway stance."
        ]
    return []


def check_car_teleport_or_drive_away(text: str) -> list[str]:
    """Catch impossible 15s car-boarding + drive-away or outdoor-car-to-indoor-kitchen teleport mid-clip."""
    m_sa = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", text, re.S | re.I)
    sa_txt = (m_sa.group(1) if m_sa else "").lower()
    m_perf = re.search(r"15-SECOND PERFORMANCE AND DIALOGUE:\s*(.*)$", text, re.S | re.I)
    perf_non_spoken = strip_spoken_dialogue(m_perf.group(1) if m_perf else text).lower()
    issues: list[str] = []
    m_drive = re.search(r"\b(?:sedan|car|suv|truck|vehicle)\s+(?:pulls\s+away|departs|drives\s+away|speeds\s+away|drives\s+off)\b", perf_non_spoken)
    if m_drive:
        issues.append(
            f"Illogical 15s vehicle departure ('{m_drive.group(0)}'): climbing into a car and driving away inside 15s breaks AI vehicle physics. "
            "Keep the vehicle parked and characters grounded beside the car/open door for all 15 seconds."
        )
    is_outdoor_anchor = bool(re.search(r"\b(?:driveway|porch|curb|parking\s+lot|outside\s+their|outside\s+a|beside\s+[^\n.]{0,30}(?:sedan|car|suv|truck))\b", sa_txt))
    m_tele = re.search(r"\bcut\s+to\b[^.\n]{0,50}\b(?:in\s+the\s+(?:kitchen|bedroom|office|living\s+room)|indoors)\b", perf_non_spoken)
    if is_outdoor_anchor and m_tele:
        issues.append(
            f"Single-location 15s teleport violation ('{m_tele.group(0)}'): Frame 0 starts outdoors beside a car/porch, "
            "then teleports indoors mid-clip. Keep all 15 seconds in ONE continuous outdoor location."
        )
    return issues


def check_solo_man_phone_call(text: str) -> list[str]:
    """Flag low-CTR 1-person lone-man phone-call scripts in empty indoor rooms (exempt COVERT_PA1/PA2 spying scenes)."""
    if _COVERT_SCENE_RE.search(text) or re.search(r"\b(?:silhouette|hiding\s+behind|behind\s+the\s+(?:wall|door|sliding))\b", text, re.I):
        return []
    m_sa = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", text, re.S | re.I)
    if not m_sa:
        return []
    sa = m_sa.group(1)
    sa_low = sa.lower()
    # Must be a phone-at-ear scene
    if not re.search(r"\b(?:smartphone|phone)\s+(?:already\s+)?(?:at|to|pressed\s+to)\s+(?:his)\s+(?:right\s+|left\s+)?ear\b", sa_low):
        return []
    # Exempt if background guests/crowd or another visible person on screen
    if re.search(r"\b(?:guests?|coworkers?|patrons?|diners?|crowd|friends?|bystanders?)\b", sa_low):
        return []
    # Count foreground/middle-ground positional placements (LEFT / CENTER / RIGHT)
    pos_hits = re.findall(r"\b(?:LEFT|RIGHT|CENTER)\s+(?:FOREGROUND|MIDDLE\s+GROUND)\b", sa)
    if len(pos_hits) >= 2:
        return []
    if re.search(r"\b(?:office|kitchen|living\s+room|bedroom|study|hallway|den)\b", sa_low):
        return [
            "Low-CTR 1-person solo man phone-call scene detected in SCENE ANCHOR: never stage 15s with only one lone man "
            "holding a phone to his ear in an empty room. Flip camera to the glamorous female-lead end of the call (with props/4-6 blurred guests) "
            "OR stage the hook's live face-to-face confrontation scene instead."
        ]
    return []


def validate_image_prompts_file(scripts_dir: Path, targets: list[str]) -> list[dict[str, Any]]:
    """Validate dedicated Frame-0 IMAGE_PROMPTS_JSON generated by ChatGPT API for SV3."""
    ip_path = scripts_dir / "image_prompts.json"
    if not ip_path.exists():
        return []
    try:
        raw = json.loads(ip_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [{"index": "ALL", "issues": [f"Invalid JSON in image_prompts.json: {exc}"]}]
    if isinstance(raw, dict) and isinstance(raw.get("image_prompts"), dict):
        raw = raw["image_prompts"]
    if not isinstance(raw, dict):
        return [{"index": "ALL", "issues": ["image_prompts.json must be a JSON object mapping '01'..'10' to prompt strings."]}]

    normalized: dict[str, str] = {}
    for k, v in raw.items():
        mk = re.search(r"(\d{1,2})", str(k))
        if mk and isinstance(v, str):
            normalized[f"{int(mk.group(1)):02d}"] = v.strip()

    jargon_re = re.compile(r"\b(?:FIRST SPEAKER|FIRST LISTENER|FIRST DIALOGUE TARGET|15-SECOND PERFORMANCE|upcoming speaker|intended listener)\b|→", re.IGNORECASE)
    cam_gaze_re = re.compile(r"\b(?:looking|looks|staring|stares|gazing|gazes)\s+(?:directly\s+)?(?:into|at)\s+the\s+camera(?:\s+lens)?\b", re.IGNORECASE)
    cam_neg_re = re.compile(r"\b(?:never|not|neither|no\s+one|nobody|none|without|avoid\w*|don't|doesn't|do\s+not|does\s+not)\b", re.IGNORECASE)
    adult_minor_re = re.compile(r"\(age\s+(?:1[89]|[2-9]\d)[^)]*\)\s*[—–-]\s*CHILD/MINOR", re.IGNORECASE)
    crowded_guests_re = re.compile(
        r"\b(?:eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|[89]|[1-9]\d)\s+"
        r"(?:[a-z0-9-]+\s+){0,4}(?:guests?|diners?|witnesses?|bystanders?|onlookers?|partygoers?)\b",
        re.IGNORECASE,
    )
    crowd_frozen_pose_re = re.compile(
        r"\b(?:hands?\s+(?:covering|over|pressed\s+to|clapped\s+over)\s+(?:their\s+)?mouths?|"
        r"phones\s+(?:visible\s+in\s+their\s+hands|visible|raised|held\s+up|out\s+recording)|"
        r"several\s+(?:holding|raising)\s+phones)\b",
        re.IGNORECASE,
    )
    pose_neg_re = re.compile(r"\b(?:no|never|without|zero|not|avoid\w*)\b", re.IGNORECASE)

    bad: list[dict[str, Any]] = []
    for idx in targets:
        p = normalized.get(idx, "")
        iss: list[str] = []
        if not p:
            iss.append("Missing image prompt entry.")
        elif len(p) < 120:
            iss.append(f"Image prompt too short ({len(p)} chars; need >=120 chars of pure visual Frame-0 detail).")
        else:
            if jargon_re.search(p):
                iss.append("Contains video-script jargon (FIRST SPEAKER / intended listener / 15-SECOND PERFORMANCE / →); keep IMAGE_PROMPT purely visual.")
            for m_cg in cam_gaze_re.finditer(p):
                prefix = p[max(0, m_cg.start() - 32) : m_cg.start()]
                if not cam_neg_re.search(prefix):
                    iss.append("Directs character to look at/into camera lens; enforce natural interpersonal eyeline only.")
                    break
            if adult_minor_re.search(p):
                iss.append("Adult character (age >= 18) tagged as CHILD/MINOR.")
            if _MOJIBAKE_UTF8_RE.search(p):
                iss.append("UTF-8 mojibake characters detected in image prompt.")
            if re.search(r"\bdaybeds?\b", p, re.IGNORECASE):
                iss.append(
                    "Banned prop term 'daybed' detected in Frame-0 prompt (trips Muse bed-scene safety filter). "
                    "Replace with 'cushioned beach lounger', 'cabana sofa', or 'beach chair'."
                )
            if re.search(r"\blies\s+(?:in\s+the\s+)?(?:LEFT|RIGHT|CENTER)\b", p, re.IGNORECASE) and not re.search(
                r"\b(?:kneels?|kneeling|on\s+the\s+(?:bare\s+)?(?:ground|floor|brick|stone|pavement|carpet|patio\s+floor|grass)|sprawled\s+on\s+the)\b",
                p,
                re.IGNORECASE,
            ):
                iss.append(
                    "Vague knocked-down posture ('lies LEFT/RIGHT/CENTER' without explicit floor/ground or one-knee posture): "
                    "SV3 misreads vague 'lies' on patios as lounging in a wicker armchair. Use 'kneels on one knee directly on the bare ground/floor, zero foreground chairs'."
                )
            m_crowd = crowded_guests_re.search(p)
            if m_crowd:
                iss.append(
                    f"Overcrowded background guests ('{m_crowd.group(0)}'): cap visible background guests to 4-6 candidly seated adults "
                    "at staggered rear tables in heavy 85mm f/1.8 bokeh (never pack 8+ guests in horizontal rows)."
                )
            for m_pose in crowd_frozen_pose_re.finditer(p):
                prefix = p[max(0, m_pose.start() - 24) : m_pose.start()]
                if not pose_neg_re.search(prefix):
                    iss.append(
                        f"Static cliché Frame-0 crowd pose ('{m_pose.group(0)}'): omit hands covering mouths and raised phones on background guests "
                        "so Muse Video 2 can animate natural reactions instead of freezing them."
                    )
                    break

            # Cross-check visible Frame-0 speakers/listeners in script_{idx}.txt vs IMAGE_PROMPTS_JSON[idx]
            # Prevents stale IMAGE_PROMPTS_JSON character/gender swaps (e.g. story_453 Roland vs Vanessa, story_551 Noah vs Rachel).
            sp_file = scripts_dir / f"script_{idx}.txt"
            if sp_file.exists():
                stxt = repair_mojibake(sp_file.read_text(encoding="utf-8"))
                m_sa = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", stxt, re.S | re.I)
                sa_txt = m_sa.group(1) if m_sa else ""
                m_early = re.search(r"00\.00[–-]03\.00s(.*?)(?:06\.00|\Z)", stxt, re.S)
                early_txt = m_early.group(1) if m_early else ""
                if early_txt:
                    non_person_tokens = {
                        "the", "phone", "speaker", "door", "room", "camera", "screen", "man", "woman",
                        "boy", "girl", "child", "wife", "husband", "mom", "dad", "mother", "father",
                        "son", "daughter", "sister", "brother", "friend", "boss", "manager", "lawyer",
                        "doctor", "nurse", "officer", "guard", "waiter", "server", "stranger", "guest",
                        "himself", "herself", "themselves", "audience", "crowd", "table", "everyone",
                    }
                    # Split early_txt into beat chunks around Speaker -> Listener:
                    beat_iter = list(re.finditer(r"(?m)^\s*([A-Z][a-z]{2,20})\s*(?:→|->)\s*([A-Z][a-z]{2,20})\s*:\s*$", early_txt))
                    checked_names: set[str] = set()
                    for bi, bm in enumerate(beat_iter):
                        b_end = beat_iter[bi + 1].start() if bi + 1 < len(beat_iter) else len(early_txt)
                        b_body = early_txt[bm.end() : b_end]
                        b_low = b_body.lower()
                        is_remote_spk = any(
                            tok in b_low
                            for tok in ("through the phone", "through the speaker", "behind the", "muffled", "voiceover", "off-screen", "unseen")
                        )
                        cand_names: list[tuple[str, str]] = []
                        if not is_remote_spk:
                            cand_names.append(("speaker", bm.group(1)))
                        if "through the phone" not in b_low and "into the phone" not in b_low:
                            cand_names.append(("listener", bm.group(2)))
                        for role_lbl, cname in cand_names:
                            clow = cname.lower()
                            if clow in non_person_tokens or clow in checked_names:
                                continue
                            checked_names.add(clow)
                            # Skip if SCENE ANCHOR explicitly places this character concealed/behind door/outside
                            if re.search(
                                rf"\b{re.escape(cname)}\b[^.;\n]{{0,60}}\b(?:behind\s+(?:the\s+)?(?:closed\s+)?door|behind\s+it|outside\s+beyond|concealed|hidden\s+behind|unseen|on\s+the\s+phone|through\s+the\s+phone)\b",
                                sa_txt,
                                re.I,
                            ):
                                continue
                            # Also skip if name isn't in SCENE ANCHOR at all (e.g. remote phone partner)
                            if sa_txt and not re.search(rf"\b{re.escape(cname)}\b", sa_txt, re.I):
                                continue
                            if not re.search(rf"\b{re.escape(cname)}\b", p, re.I):
                                iss.append(
                                    f"Character sync mismatch with script_{idx}.txt: visible Frame-0 {role_lbl} '{cname}' "
                                    f"from script_{idx}.txt is MISSING in IMAGE_PROMPTS_JSON['{idx}']. "
                                    f"Update IMAGE_PROMPTS_JSON['{idx}'] to match script_{idx}.txt's exact Frame-0 characters, genders, and ages."
                                )
        if iss:
            bad.append({"index": idx, "issues": iss})
    return bad


def cmd_validate_scripts(args: argparse.Namespace) -> int:
    full_cfg = load_config()
    cfg = full_cfg["validation"]
    default_mode = str(full_cfg.get("topai", {}).get("default_mode", "15s"))
    scripts_dir = Path(args.dir)
    if not scripts_dir.exists():
        print(json.dumps({"ok": False, "error": f"Directory not found: {scripts_dir}"}))
        return 1

    results: list[dict[str, Any]] = []
    all_ok = True
    final_lines: dict[str, str] = {}
    pre_cliff_sigs: dict[str, str] = {}
    beat1_sigs: dict[str, str] = {}

    targets = [f"{int(x):02d}" for x in args.indices] if getattr(args, "indices", None) else [f"{i:02d}" for i in range(1, 11)]
    mode = str(getattr(args, "mode", None) or default_mode)
    suffix = str(getattr(args, "suffix", "") or "")

    for idx_str in targets:
        script_path = scripts_dir / f"script_{idx_str}{suffix}.txt"
        if not script_path.exists():
            all_ok = False
            results.append({"script": idx_str, "ok": False, "issues": ["Missing file"]})
            continue

        text = script_path.read_text(encoding="utf-8")
        lowered = text.lower()
        non_spoken_lowered = strip_spoken_dialogue(text).lower()
        spoken_text = extract_spoken_dialogue(text)
        spoken_words = count_words(spoken_text)
        spoken_lines = extract_spoken_lines(text)
        final_line = spoken_lines[-1] if spoken_lines else ""
        if final_line:
            final_lines[idx_str] = final_line
        if len(spoken_lines) >= 2:
            pre_cliff_sigs[idx_str] = " | ".join(spoken_lines[:-1])
            beat1_sigs[idx_str] = spoken_lines[0]

        issues: list[str] = []
        min_w = cfg.get(f"script_{mode}_spoken_min_words", cfg.get("script_spoken_min_words"))
        max_w = cfg.get(f"script_{mode}_spoken_max_words", cfg.get("script_spoken_max_words"))
        if spoken_words == 0:
            issues.append("No spoken dialogue found inside double quotes.")
        if min_w is not None and spoken_words < int(min_w):
            issues.append(f"Spoken words={spoken_words}, expected at least {int(min_w)}.")
        if max_w is not None and spoken_words > int(max_w):
            issues.append(f"Spoken words={spoken_words}, expected at most {int(max_w)}.")
        if "the characters' appearances must be taken from original photographs" not in lowered:
            issues.append("Missing required line: \"The characters' appearances must be taken from original photographs.\".")

        found_forbidden = [w for w in FORBIDDEN_APPEARANCE_WORDS if re.search(rf"\b{re.escape(w)}\b", non_spoken_lowered)]
        if found_forbidden:
            issues.append(f"Forbidden appearance/clothing terms found in video prompt: {found_forbidden}")

        if re.search(r"^\s*(?:SPEAKER|\[Speaker(?:\s+name)?\])\s*(?:→|->)\s*(?:LISTENER|\[Listener(?:\s+name)?\])\s*:", text, re.IGNORECASE | re.MULTILINE):
            issues.append("Literal placeholder 'SPEAKER → LISTENER:' found; replace with actual character names (e.g., 'Keira → Gavin:').")

        if _MOJIBAKE_UTF8_RE.search(text):
            issues.append("UTF-8 mojibake characters detected (e.g. 'â€”' or 'â†’'); save script as clean UTF-8.")

        issues.extend(check_frame0_speaker_presence(text))
        issues.extend(check_dialogue_pov_sanity(text))
        issues.extend(check_covert_gaze_leak(text))
        issues.extend(check_frozen_background_crowd(text))
        issues.extend(check_open_door_knock_conflict(text))
        issues.extend(check_car_teleport_or_drive_away(text))
        issues.extend(check_solo_man_phone_call(text))
        issues.extend(check_vocative_listener_opener(text))
        issues.extend(check_beat4_pronoun_and_gender_balance(text))
        if len(re.findall(r"\bSHOUTING\s+loudly\b", text, re.IGNORECASE)) >= 2:
            issues.append(
                "Over-acting cliché: 'SHOUTING loudly' appears on 2+ beats in one script. "
                "Keep at most 1 raised angry beat per clip and maintain role-based emotional contrast (e.g. cold controlled restraint)."
            )

        ok = len(issues) == 0
        if not ok:
            all_ok = False
        results.append({"script": idx_str, "file": script_path.name, "ok": ok, "spoken_words": spoken_words, "issues": issues})

    # Flag repetitive "Hah!" / "Ha!" spoken openers across the 10 scripts
    hah_scripts = [
        r["script"]
        for r in results
        if r.get("file") and (scripts_dir / r["file"]).exists()
        and re.search(r'["“]\s*(?:hah|ha)[!.,—-]', (scripts_dir / r["file"]).read_text(encoding="utf-8"), re.IGNORECASE)
    ]
    if len(hah_scripts) >= 2:
        all_ok = False
        for r in results:
            if r["script"] in hah_scripts:
                r["ok"] = False
                r["issues"].append(
                    f"Formulaic 'Hah!' opener used across {len(hah_scripts)} scripts ({', '.join(hah_scripts)}): "
                    "remove 'Hah!'/'Ha!' laughing openers and start directly with natural punchy dialogue."
                )

    cliffhanger_mismatch: dict[str, str] | None = None
    require_ident_cliff = bool(cfg.get("require_identical_cliffhanger", False))
    if require_ident_cliff and len(targets) == 10 and len(final_lines) == 10 and len(set(final_lines.values())) > 1:
        counts: dict[str, int] = {}
        for v in final_lines.values():
            counts[v] = counts.get(v, 0) + 1
        majority = max(counts, key=lambda k: counts[k])
        mismatched = {k: v for k, v in final_lines.items() if v != majority}
        if mismatched:
            all_ok = False
            cliffhanger_mismatch = mismatched

    dialogue_diversity_issues: list[str] = []
    if len(targets) == 10 and len(pre_cliff_sigs) >= 8:
        by_pre: dict[str, list[str]] = {}
        for idx_k, sig in pre_cliff_sigs.items():
            by_pre.setdefault(sig, []).append(idx_k)
        dup_groups = [ids for ids in by_pre.values() if len(ids) >= 3]
        if dup_groups:
            all_ok = False
            dialogue_diversity_issues.append(
                f"Identical Beats 1-3 dialogue copy-pasted across scripts {dup_groups}. "
                "ONLY Beat 4 cliffhanger should match; rewrite Beats 1-3 so each script has distinct dialogue wording."
            )
        elif len(by_pre) < 7:
            all_ok = False
            dialogue_diversity_issues.append(
                f"Too little Beats 1-3 dialogue diversity ({len(by_pre)} unique sets across 10 scripts; require >=7 distinct Beats 1-3 sets)."
            )

        by_b1: dict[str, list[str]] = {}
        for idx_k, b1 in beat1_sigs.items():
            by_b1.setdefault(b1, []).append(idx_k)
        b1_dups = [ids for ids in by_b1.values() if len(ids) >= 5]
        if b1_dups:
            all_ok = False
            dialogue_diversity_issues.append(
                f"Beat 1 opening line repeated identically across 5+ scripts {b1_dups}. Vary the opening hook phrasing across scripts."
            )

    img_prompt_issues = validate_image_prompts_file(scripts_dir, targets)
    if img_prompt_issues:
        all_ok = False

    out_payload: dict[str, Any] = {"ok": all_ok, "scripts": results}
    if cliffhanger_mismatch is not None:
        out_payload["cliffhanger_mismatch"] = cliffhanger_mismatch
    if dialogue_diversity_issues:
        out_payload["dialogue_diversity_issues"] = dialogue_diversity_issues
    if img_prompt_issues:
        out_payload["image_prompts_issues"] = img_prompt_issues
    print(json.dumps(out_payload, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


def compute_dhash(img: Image.Image, hash_size: int = 8) -> int:
    """Compute 64-bit difference hash (dHash) for duplicate image detection."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    arr = np.asarray(gray, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = diff.flatten()
    h = 0
    for bit in bits:
        h = (h << 1) | int(bit)
    return h


def hamming_distance(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


def cmd_validate_images(args: argparse.Namespace) -> int:
    cfg = load_config()["validation"]
    img_dir = Path(args.dir)
    if not img_dir.exists():
        print(json.dumps({"ok": False, "error": f"Directory not found: {img_dir}"}))
        return 1

    target_ratio = cfg["image_aspect_target"]
    tol = cfg["image_aspect_tolerance"]
    max_hamming = cfg["image_duplicate_max_hamming"]

    frames: list[dict[str, Any]] = []
    hashes: list[tuple[str, int]] = []
    regenerate: list[str] = []

    targets = [f"{int(x):02d}" for x in args.indices] if getattr(args, "indices", None) else [f"{i:02d}" for i in range(1, 11)]
    suffix = str(getattr(args, "suffix", "") or "")
    for i_str in targets:
        name = f"frame_{i_str}{suffix}.png"
        path = img_dir / name
        if not path.exists() or path.stat().st_size == 0:
            frames.append({"frame": i_str, "ok": False, "status": "MISSING"})
            regenerate.append(i_str)
            continue

        try:
            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im:
                w, h = im.size
                ratio = w / h if h else 0.0
                arr = np.asarray(im.convert("RGB"), dtype=np.float32)
                std_dev = float(arr.std())
                dhash = compute_dhash(im)
        except Exception as exc:
            frames.append({"frame": i_str, "ok": False, "status": "CORRUPT", "error": str(exc)})
            regenerate.append(i_str)
            continue

        issues: list[str] = []
        if h < 512 or w >= h or abs(ratio - target_ratio) > tol:
            issues.append(f"WRONG_RATIO ({w}x{h}, ratio={ratio:.3f}, expected ~0.5625 portrait 9:16)")
        if std_dev < 8.0:
            issues.append(f"BLANK_OR_SOLID (std_dev={std_dev:.2f})")

        dup_of = None
        for prev_id, prev_hash in hashes:
            dist = hamming_distance(dhash, prev_hash)
            if dist <= max_hamming:
                dup_of = {"frame": prev_id, "hamming_distance": dist}
                issues.append(f"DUPLICATE_OF frame_{prev_id} (hamming={dist})")
                break

        hashes.append((i_str, dhash))
        ok = len(issues) == 0
        if not ok:
            regenerate.append(i_str)
        frames.append(
            {
                "frame": i_str,
                "ok": ok,
                "size": f"{w}x{h}",
                "ratio": round(ratio, 4),
                "std_dev": round(std_dev, 2),
                "duplicate_of": dup_of,
                "issues": issues,
            }
        )

    cover_status = None
    cover_path = img_dir / "cover.png"
    if cover_path.exists():
        try:
            with Image.open(cover_path) as im:
                w, h = im.size
                ratio = w / h if h else 0.0
                cover_status = {
                    "exists": True,
                    "ok": h >= 512 and w < h and abs(ratio - target_ratio) <= tol,
                    "size": f"{w}x{h}",
                }
        except Exception as exc:
            cover_status = {"exists": True, "ok": False, "error": str(exc)}

    result = {
        "ok": len(regenerate) == 0,
        "regenerate_frames": regenerate,
        "frames": frames,
        "cover": cover_status,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def cmd_validate_chapter(args: argparse.Namespace) -> int:
    cfg = load_config()["validation"]
    path = Path(args.path)
    if not path.exists():
        print(json.dumps({"ok": False, "error": f"File not found: {path}"}))
        return 1

    text = path.read_text(encoding="utf-8").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    header = lines[0] if lines else ""
    words = count_words(text)

    issues: list[str] = []
    if not re.match(r"^CHAPTER \d+:[A-Z0-9 '\-:,!?.\"&]+$", header):
        issues.append(
            f"Invalid chapter header '{header}'. Must be ALL CAPS with Arabic number and no Markdown, e.g. 'CHAPTER 1:THE SILVER GOWN'."
        )
    if words < cfg["chapter_min_words"] or words > cfg["chapter_max_words"]:
        issues.append(
            f"Word count {words} outside [{cfg['chapter_min_words']}, {cfg['chapter_max_words']}]."
        )
    if args.is_final and not text.rstrip().endswith("THE END"):
        issues.append("Final chapter must end with 'THE END'.")

    result = {
        "ok": len(issues) == 0,
        "header": header,
        "words": words,
        "issues": issues,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Validators for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_h = sub.add_parser("validate-hook")
    p_h.add_argument("path")
    p_h.set_defaults(func=cmd_validate_hook)

    p_s = sub.add_parser("validate-scripts", help="Validate 10 video scripts (15s default or 20s mode)")
    p_s.add_argument("dir")
    p_s.add_argument("--mode", choices=["20s", "15s"], default=None)
    p_s.add_argument("--suffix", default="", help="Optional filename suffix e.g. '-ver 2'")
    p_s.add_argument("--indices", nargs="*", default=None, help="Optional subset e.g. 01 05 06")
    p_s.set_defaults(func=cmd_validate_scripts)

    p_i = sub.add_parser("validate-images")
    p_i.add_argument("dir")
    p_i.add_argument("--suffix", default="", help="Optional filename suffix e.g. '-ver 2'")
    p_i.add_argument("--indices", nargs="*", default=None, help="Optional subset e.g. 01 02 03")
    p_i.set_defaults(func=cmd_validate_images)

    p_c = sub.add_parser("validate-chapter")
    p_c.add_argument("path")
    p_c.add_argument("--is-final", action="store_true")
    p_c.set_defaults(func=cmd_validate_chapter)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
