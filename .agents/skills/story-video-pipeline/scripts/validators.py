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


def repair_mojibake(text: str) -> str:
    """Repair UTF-8 byte sequences that were mis-decoded as Latin-1 (e.g. 'â€”' -> '—', 'â†’' -> '→')."""
    if not text:
        return text

    def _decode_match(m: re.Match[str]) -> str:
        chunk = m.group(0)
        try:
            return chunk.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return chunk

    return _MOJIBAKE_UTF8_RE.sub(_decode_match, text)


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


def extract_final_spoken_line(text: str) -> str:
    """Extract and normalize the final quoted dialogue line (cliffhanger) of a script."""
    normalized = text.replace("“", '"').replace("”", '"')
    quotes = re.findall(r'"([^"]+)"', normalized)
    if not quotes:
        return ""
    last = re.sub(r"\s+", " ", quotes[-1].strip()).lower()
    return re.sub(r"[^\w\s']", "", last).strip()


def check_frame0_speaker_presence(text: str) -> list[str]:
    """Ensure every non-phone speaker in 00-15s is physically present in Frame 0 CHARACTER POSITIONS AND EYELINES."""
    text = repair_mojibake(text)
    m_pos = re.search(
        r"CHARACTER POSITIONS AND EYELINES:\s*(.*?)(?:\n\s*FIRST SPEAKER:|\Z)",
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

        non_quoted_ctx = (before_ctx + "\n" + after_ctx).lower()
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


def strip_spoken_dialogue(text: str) -> str:
    """Remove quoted spoken lines so appearance rules only check stage/camera directions."""
    normalized = text.replace("“", '"').replace("”", '"')
    return re.sub(r'"[^"]*"', " ", normalized)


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
        final_line = extract_final_spoken_line(text)
        if final_line:
            final_lines[idx_str] = final_line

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

        ok = len(issues) == 0
        if not ok:
            all_ok = False
        results.append({"script": idx_str, "file": script_path.name, "ok": ok, "spoken_words": spoken_words, "issues": issues})

    cliffhanger_mismatch: dict[str, str] | None = None
    if len(targets) == 10 and len(final_lines) == 10 and len(set(final_lines.values())) > 1:
        counts: dict[str, int] = {}
        for v in final_lines.values():
            counts[v] = counts.get(v, 0) + 1
        majority = max(counts, key=lambda k: counts[k])
        mismatched = {k: v for k, v in final_lines.items() if v != majority}
        if mismatched:
            all_ok = False
            cliffhanger_mismatch = mismatched

    out_payload: dict[str, Any] = {"ok": all_ok, "scripts": results}
    if cliffhanger_mismatch is not None:
        out_payload["cliffhanger_mismatch"] = cliffhanger_mismatch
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
