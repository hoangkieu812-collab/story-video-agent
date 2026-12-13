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
    "blonde",
    "brunette",
    "1m72",
    "1m86",
    "european",
    "model figure",
)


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


def extract_spoken_dialogue(text: str) -> str:
    """Extract spoken lines inside quotes from a script file."""
    normalized = text.replace("“", '"').replace("”", '"')
    quotes = re.findall(r'"([^"]+)"', normalized)
    return " ".join(quotes)


def cmd_validate_scripts(args: argparse.Namespace) -> int:
    cfg = load_config()["validation"]
    scripts_dir = Path(args.dir)
    if not scripts_dir.exists():
        print(json.dumps({"ok": False, "error": f"Directory not found: {scripts_dir}"}))
        return 1

    results: list[dict[str, Any]] = []
    all_ok = True

    for i in range(1, 11):
        script_path = scripts_dir / f"script_{i:02d}.txt"
        if not script_path.exists():
            all_ok = False
            results.append({"script": f"{i:02d}", "ok": False, "issues": ["Missing file"]})
            continue

        text = script_path.read_text(encoding="utf-8")
        lowered = text.lower()
        spoken_text = extract_spoken_dialogue(text)
        spoken_words = count_words(spoken_text)

        issues: list[str] = []
        if spoken_words < cfg["script_spoken_min_words"] or spoken_words > cfg["script_spoken_max_words"]:
            issues.append(
                f"Spoken words={spoken_words}, expected {cfg['script_spoken_min_words']}-{cfg['script_spoken_max_words']}."
            )
        if "ngoại hình các nhân vật phải lấy từ ảnh gốc" not in lowered:
            issues.append("Missing required line: 'Ngoại hình các nhân vật phải lấy từ ảnh gốc'.")

        found_forbidden = [w for w in FORBIDDEN_APPEARANCE_WORDS if re.search(rf"\b{re.escape(w)}\b", lowered)]
        if found_forbidden:
            issues.append(f"Forbidden appearance/clothing terms found in video prompt: {found_forbidden}")

        ok = len(issues) == 0
        if not ok:
            all_ok = False
        results.append({"script": f"{i:02d}", "ok": ok, "spoken_words": spoken_words, "issues": issues})

    print(json.dumps({"ok": all_ok, "scripts": results}, ensure_ascii=False, indent=2))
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

    for i in range(1, 11):
        name = f"frame_{i:02d}.png"
        path = img_dir / name
        if not path.exists() or path.stat().st_size == 0:
            frames.append({"frame": f"{i:02d}", "ok": False, "status": "MISSING"})
            regenerate.append(f"{i:02d}")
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
            frames.append({"frame": f"{i:02d}", "ok": False, "status": "CORRUPT", "error": str(exc)})
            regenerate.append(f"{i:02d}")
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

        hashes.append((f"{i:02d}", dhash))
        ok = len(issues) == 0
        if not ok:
            regenerate.append(f"{i:02d}")
        frames.append(
            {
                "frame": f"{i:02d}",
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

    p_s = sub.add_parser("validate-scripts")
    p_s.add_argument("dir")
    p_s.set_defaults(func=cmd_validate_scripts)

    p_i = sub.add_parser("validate-images")
    p_i.add_argument("dir")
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
