"""Reusable 3-tier Deep Post-Batch QA for story-video-pipeline (v3 — 15fps Vision + ROI + Whisper + multi-key GPT rotation).

See references/qa_checklist.md for the full 24-pattern defect registry.

Tier 1 (Code + FFmpeg + optional local faster-whisper, 0 LLM tokens):
  - File integrity: 10/10 MP4s, duration >= 14.5s, resolution in {720x1280, 1080x1920},
    low-bitrate/size guard (<4.5MB for 720p, <14.0MB for 1080p), audio present.
  - Split F0 voice-gender & voiced-sample check (0-9.5s vs 9.5-15s): catches speaker swaps (143#07)
    and broken/wrong-gender PA2 final whispers (PA2#02).
  - Optional --whisper (local faster-whisper base.en, 0 API tokens): transcribes spoken lines with
    timestamps to verify final cliffhanger words & provide transcript context to Tier-2 Vision.
  - Audio tail energy check (last 200ms) on >=38w scripts.
  - Video cut/loop detectors: hard_cut (diff >= 50 & >= 3.5x median), chaotic_cuts (med_diff >= 32 or >=3 big jumps),
    and frame0_reset_loop (hard reset back to Frame 0 late in clip).
  - Script & image-prompt audits:
      * adult_tagged_as_child (scans topai_image_prompts.json / image_prompts.json)
      * ungendered_role (Dancer/Stranger/Server...)
      * photo_morph_risk (photo of journal/letter without phone lock)
      * phantom_prop (prop interaction in 00-15s absent from Frame 0)
      * door_endstate_missing (newcomer enters without end-state)
      * distant_speaker_conflict (wide <12% out-of-focus speaker)
      * covert_gaze_leak (reuses validators.check_covert_gaze_leak)
      * spy_proximity / PA2 rack-focus / doorway_arrival / 3-shot tagging

Tier 2 (GPT Vision QA on 15-frame 1fps strips + high-res ROI crops + script + Whisper transcript):
  - Triggered when --vision is passed, controlled by --vision-level:
      * selective : only high-risk Tier-1/PA2/spy/doorway clips (lowest GPT token cost)
      * thorough  : (default when --vision) all flagged, risky, covert, doorway, prop, or 3-shot clips
      * full      : all 10/10 videos per story (maximum coverage for prompt/pipeline tuning)
  - Rotates deterministically across all configured openai_api_keys for parallel throughput.

Tier 3 (Agent / Human Escalation on Native MP4):
  - Emits compact qa_report.json + qa_report.csv highlighting confirmed SEVERE / lip-sync suspect clips
    with saved 15-frame strips, ROI crops, and MP4 paths so the agent/human inspects only flagged red cases.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import math
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import openai_content  # noqa: E402
import pipeline_manager as pm  # noqa: E402
import validators  # noqa: E402

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = "ffmpeg"

import numpy as np  # noqa: E402
import requests  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

DUR_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
RES_RE = re.compile(r"Stream.*Video:.*?(\d{3,4})x(\d{3,4})")

SPY_RE = re.compile(
    r"\b(?:balcony|distant\s+(?:balcony|house|window|figure)|watching\s+from|watches?\s+from|"
    r"through\s+the\s+(?:crack|half-closed\s+door)|peeks?|self-directed|roadside\s+mailboxes|"
    r"telephoto\s+voyeur|rack-focus|back-of-head)\b",
    re.IGNORECASE,
)
RACK_FOCUS_RE = re.compile(r"\brack-focus\b", re.IGNORECASE)
DOOR_SCENE_RE = re.compile(
    r"\b(?:front\s+door|door\s+(?:swings?\s+open|opens?|ajar|crack)|doorframe|doorway|"
    r"silent\s+newcomer|stranger\s+enters|person\s+walks?\s+inside)\b",
    re.IGNORECASE,
)
THREE_SHOT_RE = re.compile(r"\b3-shot\b|\bthree\s+characters\b", re.IGNORECASE)
PROP_INTERACT_RE = re.compile(
    r"\b(?:grips?|drops?|shatters?|spills?|slams?|raises?|lifts?|sets?\s+down|puts?\s+down|trembles?\s+around)\s+(?:her|his|the)\s+(glass|flute|goblet|cup|mug|phone|keys?)\b"
    r"|\b(?:her|his)\s+(glass|flute|goblet|cup|mug)\s+(?:falls?|shatters?|breaks?)\b",
    re.IGNORECASE,
)
NEWCOMER_RE = re.compile(
    r"\b(?:silent\s+newcomer|stranger\s+enters|person\s+walks?\s+inside|door\s+(?:swings\s+)?open)\b",
    re.IGNORECASE,
)
ENDSTATE_RE = re.compile(
    r"\b(?:does\s+not\s+close|leave[s]?\s+the\s+door\s+open|holding\s+the\s+door\s+open|stops?\s+(?:still\s+)?inside\s+the\s+(?:doorway|threshold))\b",
    re.IGNORECASE,
)
GENERIC_ROLE_RE = re.compile(r"(?m)^\s*(Dancer|Stranger|Server|Waiter|Waitress|Assistant|Guard|Clerk)\s+(?:stands?|sits?|walks?|is\b|→)")
PHOTO_OBJ_RE = re.compile(r"\bphoto(?:graph)?\s+of\s+(?:a|an|the|his|her|their)\s+(journal|book|notebook|letter|note|ring|document|contract)\b", re.IGNORECASE)
PHONE_LOCK_RE = re.compile(r"\bnever\s+morph|\bremains?\s+a\s+(?:sleek\s+)?(?:black\s+)?(?:smartphone|phone)\b", re.IGNORECASE)
DISTANT_SPEAK_CUE_RE = re.compile(r"\b(?:under\s+1[0-5]%|inaudible\s+to|tiny\s+distant)\b", re.IGNORECASE)
ADULT_AS_CHILD_RE = re.compile(
    r"(?:[A-Z][A-Za-z\s]+?\(age\s+(?:1[89]|[2-9]\d)[^)]*\)\s*—\s*CHILD/MINOR|"
    r"CHILDREN / MINORS \(STRICT AGE & MODESTY LOCK\):[^\n.]*?\(age\s+(?:1[89]|[2-9]\d))"
)

MALE_NAMES_RE = re.compile(r"\b(?:husband|mark|daniel|ethan|nathan|david|michael|colin|jace|marcus|ryan|evan|caleb|dylan|victor|grant|man)\b", re.I)
FEMALE_NAMES_RE = re.compile(r"\b(?:wife|emily|claire|elena|lauren|rachel|paige|morgan|melissa|sara|sarah|maya|nora|woman)\b", re.I)

HIGH_RISK_VISION_TAGS = {
    "hard_cut",
    "chaotic_cuts",
    "frame0_reset_loop",
    "low_bitrate",
    "pa2_rack_focus",
    "final_voice_mismatch",
    "weak_final_voice",
    "whisper_missing_cliff",
    "spy_proximity",
    "doorway_arrival",
    "covert_gaze_leak",
}
ROI_TRIGGER_TAGS = {
    "pa2_rack_focus",
    "photo_morph_risk",
    "doorway_arrival",
    "low_bitrate",
    "chaotic_cuts",
    "frame0_reset_loop",
    "phantom_prop",
}
OUTPUT_BILLING_MULTIPLIER = 3  # gateway output_multiplier=3 on tuansieure.online


def _median_f0(pcm: np.ndarray, t0: float, t1: float, sr: int = 16000) -> tuple[float | None, int]:
    seg = pcm[int(t0 * sr) : min(pcm.size, int(t1 * sr))]
    win, hop = 480, 240
    f0s: list[float] = []
    for s in range(0, len(seg) - win, hop):
        fr = seg[s : s + win]
        if float(np.sqrt(np.mean(fr ** 2))) < 0.018:
            continue
        fr = fr - np.mean(fr)
        ac = np.correlate(fr, fr, mode="full")[win - 1 :]
        if 200 < len(ac):
            lag = 53 + int(np.argmax(ac[53:200]))
            if ac[lag] > 0.35 * ac[0]:
                f0s.append(sr / lag)
    if not f0s:
        return None, 0
    return round(float(np.median(f0s)), 1), len(f0s)


def _expected_gender(speaker: str) -> str | None:
    if MALE_NAMES_RE.search(speaker):
        return "MALE"
    if FEMALE_NAMES_RE.search(speaker):
        return "FEMALE"
    return None


def _run_ffmpeg_retry(cmd: list[str], *, timeout: int = 60, retries: int = 2) -> subprocess.CompletedProcess[bytes] | None:
    """Run an ffmpeg subprocess with retry on TimeoutExpired; return None if all attempts time out."""
    for attempt in range(max(1, retries)):
        try:
            return subprocess.run(cmd, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            if attempt + 1 >= max(1, retries):
                return None
    return None


def _probe_mp4(mp4: pathlib.Path, *, check_cuts: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "file": mp4.name,
        "size_mb": round(mp4.stat().st_size / (1024 * 1024), 2),
        "duration": None,
        "resolution": None,
        "audio_ok": False,
        "tail_cut": False,
        "low_bitrate": False,
        "f0_early": None,
        "f0_early_n": 0,
        "f0_late": None,
        "f0_late_n": 0,
        "max_diff": None,
        "med_diff": None,
        "hard_cut": False,
        "chaotic_cuts": False,
        "frame0_reset_loop": False,
        "probe_timeout": False,
    }
    proc = _run_ffmpeg_retry(
        [FFMPEG, "-hide_banner", "-i", str(mp4), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
        timeout=60,
        retries=2,
    )
    if proc is None:
        out["probe_timeout"] = True
    else:
        stderr = proc.stderr.decode("utf-8", errors="ignore")
        md = DUR_RE.search(stderr)
        if md:
            out["duration"] = round(int(md.group(1)) * 3600 + int(md.group(2)) * 60 + float(md.group(3)), 2)
        mr = RES_RE.search(stderr)
        if mr:
            out["resolution"] = f"{mr.group(1)}x{mr.group(2)}"

        if out["resolution"] == "1080x1920" and out["size_mb"] < 14.0:
            out["low_bitrate"] = True
        elif out["resolution"] == "720x1280" and out["size_mb"] < 4.5:
            out["low_bitrate"] = True

        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size >= 16000:
            out["audio_ok"] = True
            win = 800
            blocks = pcm[: (pcm.size // win) * win].reshape(-1, win)
            rms = np.sqrt(np.mean(blocks ** 2, axis=1)) + 1e-9
            active_thresh = float(np.percentile(rms, 80))
            active_mask = rms >= max(active_thresh * 0.25, 0.008)
            active_rms = float(np.median(rms[active_mask])) if np.any(active_mask) else float(np.median(rms))
            tail_ratio = float(np.max(rms[-4:])) / (active_rms + 1e-9)
            quiet_floor = max(0.22 * active_rms, 0.008)
            trailing_quiet = 0
            for v in reversed(rms):
                if v < quiet_floor:
                    trailing_quiet += 1
                else:
                    break
            if active_rms > 0.012 and tail_ratio >= 0.45 and trailing_quiet * 0.05 <= 0.10:
                out["tail_cut"] = True
            out["f0_early"], out["f0_early_n"] = _median_f0(pcm, 0.5, 9.5)
            out["f0_late"], out["f0_late_n"] = _median_f0(pcm, 9.5, 14.8)

    if check_cuts:
        vp = _run_ffmpeg_retry(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(mp4),
             "-vf", "fps=2,scale=96:170,format=gray", "-f", "rawvideo", "pipe:1"],
            timeout=60,
            retries=2,
        )
        if vp is None:
            out["probe_timeout"] = True
        else:
            fsize = 96 * 170
            nf = len(vp.stdout) // fsize
            if nf >= 10:
                frames = np.frombuffer(vp.stdout[: nf * fsize], dtype=np.uint8).reshape(nf, 170, 96).astype(np.float32)
                diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2))
                max_d = float(np.max(diffs))
                med_d = float(np.median(diffs)) + 1e-6
                big_jumps = int(np.sum(diffs >= 45.0))
                out["max_diff"] = round(max_d, 1)
                out["med_diff"] = round(med_d, 1)
                out["hard_cut"] = max_d >= 50.0 and max_d >= 3.5 * med_d
                out["chaotic_cuts"] = (med_d >= 32.0) or (big_jumps >= 3)
                if nf >= 22:
                    d_f0 = np.mean(np.abs(frames - frames[0]), axis=(1, 2))
                    mid_peak = float(np.max(d_f0[6:20]))
                    late_min = float(np.min(d_f0[18:]))
                    if mid_peak >= 45.0 and late_min <= 22.0:
                        out["frame0_reset_loop"] = True
    return out


def _compose_grid(
    tiles: list[Image.Image],
    out_jpg: pathlib.Path,
    *,
    cols: int,
    tile_size: tuple[int, int],
    quality: int,
    gap: int = 8,
) -> pathlib.Path | None:
    if not tiles:
        return None
    tw, th = tile_size
    cols = max(1, min(cols, len(tiles)))
    rows = math.ceil(len(tiles) / cols)
    canvas_w = tw * cols + gap * max(0, cols - 1)
    canvas_h = th * rows + gap * max(0, rows - 1)
    canvas = Image.new("RGB", (canvas_w, canvas_h), (0, 0, 0))
    for i, im in enumerate(tiles):
        r, c = divmod(i, cols)
        canvas.paste(im, (c * (tw + gap), r * (th + gap)))
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_jpg, quality=quality)
    return out_jpg


def _make_15fps_strip(mp4: pathlib.Path, out_jpg: pathlib.Path, label: str) -> pathlib.Path | None:
    """Extract 15 frames at 1 fps (0.5s..14.5s) in one FFmpeg pass into a 5x3 labeled grid."""
    tw, th = 220, 391
    with tempfile.TemporaryDirectory(prefix="qa15f_") as tmp_dir:
        pattern = str(pathlib.Path(tmp_dir) / "f_%02d.jpg")
        subprocess.run(
            [FFMPEG, "-y", "-ss", "0.5", "-i", str(mp4), "-vf", "fps=1", "-frames:v", "15", "-q:v", "3", pattern],
            capture_output=True,
            timeout=45,
        )
        raw_frames = sorted(pathlib.Path(tmp_dir).glob("f_*.jpg"))
        tiles: list[Image.Image] = []
        for idx_f, fp in enumerate(raw_frames):
            ts_val = 0.5 + idx_f
            with Image.open(fp) as src:
                im = src.convert("RGB").resize((tw, th))
            d = ImageDraw.Draw(im)
            d.rectangle([0, 0, 210, 24], fill=(0, 0, 0))
            d.text((5, 4), f"{label} t={ts_val:.1f}s", fill=(255, 255, 0))
            tiles.append(im)
        return _compose_grid(tiles, out_jpg, cols=5, tile_size=(tw, th), quality=86)


def _make_roi_crop(
    mp4: pathlib.Path,
    out_jpg: pathlib.Path,
    label: str,
    ts_list: tuple[str, ...] = ("10.0", "11.5", "13.0", "14.2"),
) -> pathlib.Path | None:
    """High-res foreground/lower-half ROI crop at late timestamps to catch 3rd hand, phone morph, doorway, or aged face."""
    tw, th = 300, 400
    tiles: list[Image.Image] = []
    with tempfile.TemporaryDirectory(prefix="qaroi_") as tmp_dir:
        for ts in ts_list:
            tmp = pathlib.Path(tmp_dir) / f"roi_{ts}.png"
            subprocess.run(
                [FFMPEG, "-y", "-ss", ts, "-i", str(mp4), "-frames:v", "1", str(tmp)],
                capture_output=True,
                timeout=30,
            )
            if tmp.exists():
                with Image.open(tmp) as src:
                    im = src.convert("RGB")
                    w, h = im.size
                    crop = im.crop((0, int(h * 0.22), w, h)).resize((tw, th))
                d = ImageDraw.Draw(crop)
                d.rectangle([0, 0, 245, 24], fill=(0, 0, 0))
                d.text((5, 4), f"{label} ROI t={ts}s", fill=(90, 255, 130))
                tiles.append(crop)
        return _compose_grid(tiles, out_jpg, cols=len(ts_list), tile_size=(tw, th), quality=90)


def _select_keys_for_clip(story_id: str, clip_idx: str) -> list[str]:
    """Rotate configured OpenAI keys per story + clip index so Vision QA load spreads across all keys."""
    keys = openai_content.select_openai_api_keys(story_id)
    if len(keys) <= 1:
        return keys
    try:
        offset = int(clip_idx) % len(keys)
    except ValueError:
        offset = 0
    return keys[offset:] + keys[:offset]


def _vision_check(
    cfg: dict[str, Any],
    story_id: str,
    clip_idx: str,
    image_paths: list[pathlib.Path],
    *,
    reason: str,
    script_text: str = "",
    tier1_flags: list[str] | None = None,
    whisper_segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Send 15fps strip (and optional ROI crop) + script + Whisper transcript to GPT Vision with multi-key rotation."""
    oa = cfg.get("openai", {})
    base_url = str(oa.get("base_url") or "").rstrip("/")
    model = str(oa.get("vision_qa_model") or oa.get("audit_model") or oa.get("default_model") or "gpt-6.3-astra")
    try:
        keys = _select_keys_for_clip(story_id, clip_idx)
    except Exception as exc:
        return {"ok": False, "error": f"missing_openai_key: {exc}"}
    if not base_url or not keys:
        return {"ok": False, "error": "missing_openai_key"}

    script_snippet = (script_text or "").strip()
    if len(script_snippet) > 1800:
        script_snippet = script_snippet[:1800] + "\n...[truncated]"
    flags_line = ", ".join(tier1_flags or []) or "none"
    transcript_line = (
        "; ".join(f"[{s['start']}-{s['end']}s] {s['text']}" for s in whisper_segments)
        if whisper_segments
        else "unavailable"
    )

    prompt = (
        "You are a strict film QA reviewer inspecting a 15s vertical 9:16 AI drama video.\n"
        f"Attached images: (1) 15-frame 1fps strip (t=0.5s..14.5s), plus high-res ROI crop if provided.\n"
        f"Flag/context: {reason} | Tier-1 signals: {flags_line}\n"
        f"Whisper speech transcript: {transcript_line}\n"
        "Compare the visuals strictly against the script below:\n"
        f"--- SCRIPT ---\n{script_snippet or '(no script text)'}\n--- END SCRIPT ---\n\n"
        "Check ONLY for REAL visible defects (do NOT flag intentional script cuts or natural motion; NOTE: each tile in the 5x3 grid is a SEPARATE timestamp separated by black borders — NEVER mistake a face/shoulder near the edge of an adjacent tile for a duplicate/extra character inside the current tile):\n"
        "(1) Unnatural covert proximity (hidden observer within arm's reach in sharp focus) or unaware speakers looking at observer/camera lens,\n"
        "(2) PA2 rack-focus failure: observer turning face too early (<9s), failing to rack-focus at 11-14s, or severely aged/mutated face,\n"
        "(3) Extra 3rd hand, deformed hand/limb, or smartphone morphing into a book/paper/glowing aura,\n"
        "(4) Doorway defects: transparent glass door or ajar/peeking door spoiling hidden people at Frame 0, disembodied hand morphing through a closed solid door, duplicate character (window + door), cropped wall/door morphing, or door closing back to delete newcomer. Do NOT flag natural early door opening (7.5-9.5s) or door opening smoothly without a visible hand pushing it if the newcomer enters cleanly,\n"
        "(5) Chaotic mid-clip teleport / hard reset back to Frame 0 / wrong character gender, age, outfit, or wrong listener target (do NOT flag natural character stepping to a door or smooth camera push-in/angle change that matches the script),\n"
        "(6) Phantom prop or wrong raised photo content vs script.\n"
        'Reply strictly in compact JSON (no markdown, keep note_vi <= 25 words): '
        '{"severity":"OK|MINOR|SEVERE","defect":true|false,"patterns":["<short_tag>"],"note_vi":"<1 short Vietnamese sentence>"}'
    )

    content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for img_p in image_paths:
        b64 = base64.b64encode(img_p.read_bytes()).decode("ascii")
        content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content_parts}],
        "max_tokens": 350,
    }

    last_err = "unknown_error"
    for key in keys:
        try:
            r = requests.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload,
                timeout=90,
            )
            if r.status_code in (402, 429) or r.status_code >= 500:
                last_err = f"HTTP {r.status_code}: {r.text[:140]}"
                continue
            r.raise_for_status()
            data = r.json()
            usage_raw = data.get("usage") if isinstance(data, dict) else {}
            in_tok = int((usage_raw or {}).get("prompt_tokens") or (usage_raw or {}).get("input_tokens") or 0)
            out_tok = int((usage_raw or {}).get("completion_tokens") or (usage_raw or {}).get("output_tokens") or 0)
            usage_info = {
                "model": model,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "billed_tokens": in_tok + OUTPUT_BILLING_MULTIPLIER * out_tok,
            }
            txt = data["choices"][0]["message"]["content"].strip()
            txt_clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
            parsed: dict[str, Any] | None = None
            m = re.search(r"\{.*\}", txt_clean, re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except json.JSONDecodeError:
                    parsed = None
            if parsed is None:
                m_sev = re.search(r'"severity"\s*:\s*"(OK|MINOR|SEVERE)"', txt_clean, re.I)
                m_def = re.search(r'"defect"\s*:\s*(true|false)', txt_clean, re.I)
                m_note = re.search(r'"note_vi"\s*:\s*"([^"]*)', txt_clean)
                parsed = {
                    "severity": m_sev.group(1).upper() if m_sev else "MINOR",
                    "defect": (m_def.group(1).lower() == "true") if m_def else False,
                    "patterns": [],
                    "note_vi": m_note.group(1) if m_note else txt_clean[:140],
                }
            parsed["ok"] = True
            parsed["usage"] = usage_info
            return parsed
        except Exception as exc:
            last_err = str(exc)[:140]
            continue

    return {"ok": False, "error": last_err}


def _whisper_transcribe_mp4(whisper_model: Any, mp4: pathlib.Path, expected_last_line: str) -> dict[str, Any]:
    try:
        ap = subprocess.run(
            [FFMPEG, "-hide_banner", "-i", str(mp4), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
            capture_output=True,
            timeout=20,
        )
        pcm = np.frombuffer(ap.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        segs, _ = whisper_model.transcribe(pcm, beam_size=1)
        seg_list = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segs]
        full_txt = " ".join(s["text"] for s in seg_list).lower()
        exp_words = [w for w in re.findall(r"[a-z]{3,}", expected_last_line.lower())]
        hit = sum(1 for w in exp_words if w in full_txt)
        coverage = round(hit / max(1, len(exp_words)), 2) if exp_words else 1.0
        return {"segments": seg_list, "cliffhanger_coverage": coverage}
    except Exception as exc:
        return {"error": str(exc)[:120]}


def _escalate_severity(res: dict[str, Any], level: str) -> None:
    if level == "SEVERE":
        res["severity"] = "SEVERE"
        res["tier3_escalate"] = True
    elif level == "MINOR" and res["severity"] == "OK":
        res["severity"] = "MINOR"


def qa_one_story(
    cfg: dict[str, Any],
    runs_dir: pathlib.Path,
    sid: str,
    sheet_dir: pathlib.Path,
    *,
    use_vision: bool,
    vision_level: str = "thorough",
    vision_workers: int = 4,
    whisper_model: Any = None,
    whisper_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    sdir = pm.resolve_story_dir(cfg, runs_dir, sid)
    exp = pm.resolve_export_dir(cfg, runs_dir, sid)
    res: dict[str, Any] = {
        "story_id": sid,
        "row_index": None,
        "export_dir": str(exp) if exp else None,
        "mp4_count": 0,
        "tier1_flags": [],
        "tier2_vision": [],
        "whisper_issues": [],
        "tier3_escalate": False,
        "severity": "OK",
        "contact_sheets": [],
        "vision_usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "billed_tokens": 0},
    }
    if exp and not exp.exists() and str(exp).endswith("-part 1"):
        cand_p2 = pathlib.Path(str(exp)[:-7] + "-part 2")
        if cand_p2.exists():
            exp = cand_p2
            sdir = exp / "DATA"
            res["export_dir"] = str(exp)
    if not exp or not exp.exists():
        res["tier1_flags"].append("missing_export_dir")
        _escalate_severity(res, "SEVERE")
        return res

    st_p = sdir / "state.json"
    st: dict[str, Any] = {}
    if st_p.exists():
        st = json.loads(st_p.read_text(encoding="utf-8"))
        res["row_index"] = st.get("row_index")
        vmap_st = st.get("videos") if isinstance(st.get("videos"), dict) else {}
        stopped_ns = sorted(
            idx for idx, val in vmap_st.items()
            if str(val or "") == "stopped_policy_no_soften"
        )
        if stopped_ns:
            res["no_soften_policy_stopped_clips"] = stopped_ns
            res["tier1_flags"].append(f"no_soften_policy_stopped({','.join(stopped_ns)})")
            res["tier3_escalate"] = True
            _escalate_severity(res, "SEVERE")

    for ip_name in ("image_prompts.json", "topai_image_prompts.json"):
        ip_path = sdir / "scripts" / ip_name
        if ip_path.exists():
            ip_txt = ip_path.read_text(encoding="utf-8", errors="ignore")
            bad_child = sorted(set(ADULT_AS_CHILD_RE.findall(ip_txt)))
            if bad_child:
                res["tier1_flags"].append(f"adult_tagged_as_child({bad_child[0][:40]})")
                _escalate_severity(res, "SEVERE")
            break

    sc_dir = sdir / "scripts"
    script_texts: dict[str, str] = {}
    clip_tags: dict[str, set[str]] = {}
    clip_flags: dict[str, list[str]] = {}
    spy_clips: list[str] = []
    pa2_clips: list[str] = []
    prop_clips: list[str] = []
    door_clips: list[str] = []
    long_clips: list[str] = []
    gender_clips: list[str] = []
    morph_clips: list[str] = []
    dist_spk_clips: list[str] = []
    gaze_leak_clips: list[str] = []
    expected_final_gender: dict[str, str] = {}
    expected_final_quote: dict[str, str] = {}

    def _tag_clip(idx: str, tag: str, flag_text: str | None = None) -> None:
        clip_tags.setdefault(idx, set()).add(tag)
        if flag_text:
            clip_flags.setdefault(idx, []).append(flag_text)

    for i in range(1, 11):
        idx = f"{i:02d}"
        sp = sc_dir / f"script_{idx}.txt"
        if not sp.exists():
            continue
        txt = sp.read_text(encoding="utf-8", errors="replace").replace("“", '"').replace("”", '"')
        script_texts[idx] = txt
        parts = txt.split("15-SECOND PERFORMANCE")
        f0 = parts[0] if len(parts) > 1 else ""
        perf = parts[1] if len(parts) > 1 else ""
        ns = re.sub(r'"[^"]*"', " ", txt)

        if SPY_RE.search(ns):
            spy_clips.append(idx)
            _tag_clip(idx, "spy_proximity")
            if RACK_FOCUS_RE.search(txt):
                pa2_clips.append(idx)
                _tag_clip(idx, "pa2_rack_focus")
            if DISTANT_SPEAK_CUE_RE.search(txt):
                m_fs = re.search(r"FIRST\s+SPEAKER:\s*([^\n]+)", f0, re.I)
                fs = (m_fs.group(1).strip() if m_fs else "").lower()
                if fs and re.search(rf"\b{re.escape(fs)}\b.{{0,120}}(?:background|distant|balcony|under\s+1[0-5]%|out\s+of\s+focus)", f0, re.I | re.S):
                    dist_spk_clips.append(f"{idx}({fs})")
                    _tag_clip(idx, "distant_speaker_conflict")

        if DOOR_SCENE_RE.search(ns):
            _tag_clip(idx, "doorway_arrival")
        if THREE_SHOT_RE.search(f0):
            _tag_clip(idx, "three_shot")
        if validators.check_covert_gaze_leak(txt):
            gaze_leak_clips.append(idx)
            _tag_clip(idx, "covert_gaze_leak", "covert_gaze_leak")
        if GENERIC_ROLE_RE.search(f0):
            gender_clips.append(idx)
            _tag_clip(idx, "ungendered_role", "ungendered_role")
        if PHOTO_OBJ_RE.search(perf) and not PHONE_LOCK_RE.search(perf):
            morph_clips.append(idx)
            _tag_clip(idx, "photo_morph_risk", "photo_morph_risk")

        quotes = re.findall(r'"([^"]+)"', txt)
        if quotes:
            expected_final_quote[idx] = quotes[-1]
        sw = sum(len(re.findall(r"\b[\w'’-]+\b", q)) for q in quotes)
        if sw >= 38:
            long_clips.append(f"{idx}({sw}w)")
        # Resolve final expected voice gender: prioritize explicit MALE/FEMALE voice/whisper/voiceover tag in final beat
        # over speaker name regex (handles both '(Clear MALE/FEMALE voice...)' and '(Barely audible MALE whisper...)').
        m_last_vtag = list(re.finditer(r"\([^)\n]*\b(MALE|FEMALE)\s+(?:VOICEOVER|voice|whisper)\b", perf, re.I))
        if m_last_vtag:
            expected_final_gender[idx] = m_last_vtag[-1].group(1).upper()
        else:
            beats = re.findall(r"(?m)^\s*([A-Za-z][A-Za-z\s]{0,20}?)\s*→\s*([A-Za-z][A-Za-z\s]{0,20}?):", perf)
            if beats:
                eg = _expected_gender(beats[-1][0])
                if eg:
                    expected_final_gender[idx] = eg

        mp = PROP_INTERACT_RE.search(perf)
        if mp:
            prop = (mp.group(1) or mp.group(2) or "").lower().rstrip("s")
            prop_pat = rf"\b{re.escape(prop)}s?\b" if prop not in ("mug", "cup") else r"\b(?:mug|cup)s?\b"
            if prop and not re.search(prop_pat, f0, re.I):
                prop_clips.append(f"{idx}({prop})")
                _tag_clip(idx, "phantom_prop", f"phantom_prop({prop})")
        m_end = re.search(r"10\.00[–-]15\.00s.*$", txt, re.DOTALL)
        if m_end and NEWCOMER_RE.search(m_end.group(0)) and not ENDSTATE_RE.search(m_end.group(0)):
            door_clips.append(idx)
            _tag_clip(idx, "door_endstate_missing", "door_endstate_missing")

    mp4s = sorted(exp.glob("*.mp4"))
    res["mp4_count"] = len(mp4s)
    if len(mp4s) < 10:
        res["tier1_flags"].append(f"missing_videos({len(mp4s)}/10)")
        _escalate_severity(res, "SEVERE")

    vision_queue: list[dict[str, Any]] = []
    for mp4 in mp4s:
        m = re.match(r"^(\d{2})\.", mp4.name)
        idx = m.group(1) if m else mp4.stem[:2]
        pr = _probe_mp4(mp4, check_cuts=True)

        if pr["duration"] is not None and pr["duration"] < 14.5:
            msg = f"short_dur({idx}:{pr['duration']}s)"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "short_dur", msg)
            _escalate_severity(res, "SEVERE")
        if pr["resolution"] not in (None, "720x1280", "1080x1920"):
            msg = f"odd_res({idx}:{pr['resolution']})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "odd_res", msg)
            _escalate_severity(res, "SEVERE")
        if pr["low_bitrate"]:
            msg = f"low_bitrate({idx}:{pr['size_mb']}MB)"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "low_bitrate", msg)
            _escalate_severity(res, "SEVERE")
        if not pr["audio_ok"]:
            msg = f"no_audio({idx})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "no_audio", msg)
            _escalate_severity(res, "SEVERE")

        if pr["hard_cut"]:
            msg = f"hard_cut({idx}:max={pr['max_diff']},med={pr['med_diff']})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "hard_cut", msg)
            _escalate_severity(res, "MINOR")
        if pr["chaotic_cuts"]:
            msg = f"chaotic_cuts({idx}:med={pr['med_diff']},max={pr['max_diff']})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "chaotic_cuts", msg)
            # When Vision QA is active, let Vision verify whether high diff is a real mid-clip reset vs natural motion/push-in
            _escalate_severity(res, "MINOR" if use_vision else "SEVERE")
        if pr["frame0_reset_loop"]:
            msg = f"frame0_reset_loop({idx})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "frame0_reset_loop", msg)
            _escalate_severity(res, "SEVERE")

        eg = expected_final_gender.get(idx)
        f0l, f0ln = pr["f0_late"], pr["f0_late_n"]
        voice_suspect = False
        if eg and f0l is not None:
            if eg == "MALE" and f0l >= 180.0:
                msg = f"final_voice_mismatch({idx}:exp_M,got_{f0l}Hz)"
                res["tier1_flags"].append(msg)
                _tag_clip(idx, "final_voice_mismatch", msg)
                _escalate_severity(res, "SEVERE")
                voice_suspect = True
            elif eg == "FEMALE" and f0l <= 135.0 and f0ln >= 25:
                msg = f"final_voice_mismatch({idx}:exp_F,got_{f0l}Hz)"
                res["tier1_flags"].append(msg)
                _tag_clip(idx, "final_voice_mismatch", msg)
                _escalate_severity(res, "SEVERE")
                voice_suspect = True
            elif f0ln < 20 and idx in pa2_clips:
                msg = f"weak_final_voice({idx}:n={f0ln})"
                res["tier1_flags"].append(msg)
                _tag_clip(idx, "weak_final_voice", msg)
                _escalate_severity(res, "SEVERE")
                voice_suspect = True

        if pr["tail_cut"] and any(lc.startswith(idx + "(") for lc in long_clips):
            msg = f"tail_cut_38w({idx})"
            res["tier1_flags"].append(msg)
            _tag_clip(idx, "tail_cut", msg)
            _escalate_severity(res, "MINOR")

        tags = clip_tags.get(idx, set())
        if vision_level == "full":
            should_vision = use_vision
        elif vision_level == "selective":
            should_vision = use_vision and bool(tags & HIGH_RISK_VISION_TAGS)
        else:  # thorough (default when --vision)
            should_vision = use_vision and bool(tags)

        whisper_segs: list[dict[str, Any]] | None = None
        if whisper_model is not None and (
            idx in pa2_clips
            or pr["low_bitrate"]
            or voice_suspect
            or (eg and f0l and ((eg == "MALE" and f0l >= 170) or (eg == "FEMALE" and f0l <= 140)))
            or should_vision
        ):
            if whisper_lock is not None:
                with whisper_lock:
                    wr = _whisper_transcribe_mp4(whisper_model, mp4, expected_final_quote.get(idx, ""))
            else:
                wr = _whisper_transcribe_mp4(whisper_model, mp4, expected_final_quote.get(idx, ""))
            whisper_segs = wr.get("segments")
            if wr.get("cliffhanger_coverage", 1.0) < 0.6:
                res["whisper_issues"].append({"clip": idx, **wr})
                msg = f"whisper_missing_cliff({idx}:cov={wr.get('cliffhanger_coverage')})"
                res["tier1_flags"].append(msg)
                _tag_clip(idx, "whisper_missing_cliff", msg)
                _escalate_severity(res, "SEVERE")
                if use_vision and vision_level == "selective":
                    should_vision = True

        if should_vision:
            reason = ",".join(sorted(tags)) if tags else "full_batch_sweep"
            need_roi = bool(tags & ROI_TRIGGER_TAGS)
            vision_queue.append(
                {
                    "idx": idx,
                    "mp4": mp4,
                    "reason": reason,
                    "need_roi": need_roi,
                    "flags": list(clip_flags.get(idx, [])),
                    "whisper_segs": whisper_segs,
                }
            )

    if prop_clips:
        res["tier1_flags"].append(f"phantom_prop({','.join(prop_clips)})")
        _escalate_severity(res, "MINOR")
    if door_clips:
        res["tier1_flags"].append(f"door_endstate_missing({','.join(door_clips)})")
        _escalate_severity(res, "MINOR")
    if gender_clips:
        res["tier1_flags"].append(f"ungendered_role({','.join(gender_clips)})")
        _escalate_severity(res, "SEVERE")
    if morph_clips:
        res["tier1_flags"].append(f"photo_morph_risk({','.join(morph_clips)})")
        _escalate_severity(res, "MINOR")
    if dist_spk_clips:
        res["tier1_flags"].append(f"distant_speaker_conflict({','.join(dist_spk_clips[:5])})")
        _escalate_severity(res, "MINOR")
    if gaze_leak_clips:
        res["tier1_flags"].append(f"covert_gaze_leak({','.join(gaze_leak_clips)})")
        _escalate_severity(res, "SEVERE")
    if spy_clips:
        res["tier1_flags"].append(f"spy_proximity({','.join(spy_clips[:4])})")

    if vision_queue:
        def _run_one_vision(item: dict[str, Any]) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
            idx = item["idx"]
            mp4 = item["mp4"]
            imgs: list[pathlib.Path] = []
            strip_path = _make_15fps_strip(mp4, sheet_dir / f"{sid}_{idx}_15f.jpg", f"{sid}#{idx}")
            if strip_path:
                imgs.append(strip_path)
            if item["need_roi"]:
                roi_path = _make_roi_crop(mp4, sheet_dir / f"{sid}_{idx}_roi.jpg", f"{sid}#{idx}")
                if roi_path:
                    imgs.append(roi_path)
            if not imgs:
                return item, [], {"ok": False, "error": "frame_extract_failed"}
            vr = _vision_check(
                cfg,
                sid,
                idx,
                imgs,
                reason=item["reason"],
                script_text=script_texts.get(idx, ""),
                tier1_flags=item["flags"],
                whisper_segments=item["whisper_segs"],
            )
            return item, [str(p) for p in imgs], vr

        max_vw = max(1, min(int(vision_workers), len(vision_queue)))
        with ThreadPoolExecutor(max_workers=max_vw) as vpool:
            vfuts = [vpool.submit(_run_one_vision, item) for item in vision_queue]
            vision_entries: list[dict[str, Any]] = []
            for fut in as_completed(vfuts):
                item, img_strs, vr = fut.result()
                res["contact_sheets"].extend(img_strs)
                u = vr.get("usage")
                if isinstance(u, dict):
                    res["vision_usage"]["calls"] += 1
                    res["vision_usage"]["input_tokens"] += int(u.get("input_tokens") or 0)
                    res["vision_usage"]["output_tokens"] += int(u.get("output_tokens") or 0)
                    res["vision_usage"]["billed_tokens"] += int(u.get("billed_tokens") or 0)
                vision_entries.append({"clip": item["idx"], "reason": item["reason"], **vr})
                sev = str(vr.get("severity") or "").upper()
                if sev in ("SEVERE", "MINOR"):
                    _escalate_severity(res, sev)
            vision_entries.sort(key=lambda x: x["clip"])
            res["tier2_vision"] = vision_entries
            res["contact_sheets"].sort()

    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="3-tier deep post-batch QA (v3)")
    ap.add_argument("--story-ids", nargs="*", help="Specific story IDs (e.g. story_120 story_127)")
    ap.add_argument("--latest-batch", action="store_true", help="Inspect stories from runs/story_pipeline/batch_latest.json")
    ap.add_argument("--vision", action="store_true", help="Enable Tier-2 GPT Vision QA on 15fps strips & ROIs")
    ap.add_argument(
        "--vision-level",
        choices=("selective", "thorough", "full"),
        default="thorough",
        help="Vision coverage when --vision is set: selective (high-risk only), thorough (default, all flagged/sensitive clips), full (all 10/10 videos)",
    )
    ap.add_argument("--vision-workers", type=int, default=4, help="Concurrent GPT Vision requests per story (default: 4)")
    ap.add_argument("--whisper", action="store_true", help="Enable local faster-whisper transcript/timing verification (0 API tokens)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args()

    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    if args.story_ids:
        sids = args.story_ids
    elif args.latest_batch:
        b = json.loads((runs_dir / "batch_latest.json").read_text(encoding="utf-8"))
        sids = [s["story_id"] for s in b.get("stories", []) if s.get("story_id")]
    else:
        m = pm.load_manifest(runs_dir)
        sids = [s["story_id"] for s in m.get("stories", []) if s.get("story_id")]

    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (runs_dir / "qa_latest")
    sheet_dir = out_dir / "contact_sheets"
    out_dir.mkdir(parents=True, exist_ok=True)

    whisper_model = None
    whisper_lock = None
    if args.whisper:
        from faster_whisper import WhisperModel
        whisper_model = WhisperModel("base.en", device="cpu", compute_type="int8")
        whisper_lock = threading.Lock()

    t0 = time.monotonic()
    rows: list[dict[str, Any]] = []
    # When whisper is loaded, serialize whisper transcription via whisper_lock while still allowing story FFmpeg/Vision concurrency (capped at 3).
    max_w = max(1, min(3, args.workers)) if whisper_model is not None else max(1, args.workers)
    with ThreadPoolExecutor(max_workers=max_w) as pool:
        futs = [
            pool.submit(
                qa_one_story,
                cfg,
                runs_dir,
                sid,
                sheet_dir,
                use_vision=args.vision,
                vision_level=args.vision_level,
                vision_workers=args.vision_workers,
                whisper_model=whisper_model,
                whisper_lock=whisper_lock,
            )
            for sid in sids
        ]
        for fut in as_completed(futs):
            rows.append(fut.result())
    rows.sort(key=lambda x: x["story_id"])

    total_usage = {
        "calls": sum(r["vision_usage"]["calls"] for r in rows),
        "input_tokens": sum(r["vision_usage"]["input_tokens"] for r in rows),
        "output_tokens": sum(r["vision_usage"]["output_tokens"] for r in rows),
        "billed_tokens": sum(r["vision_usage"]["billed_tokens"] for r in rows),
    }

    report = {
        "ok": True,
        "checked_stories": len(rows),
        "elapsed_sec": round(time.monotonic() - t0, 1),
        "vision_enabled": bool(args.vision),
        "vision_level": args.vision_level if args.vision else None,
        "whisper_enabled": bool(args.whisper),
        "vision_usage": total_usage,
        "tier3_escalate_count": sum(1 for r in rows if r["tier3_escalate"]),
        "severe_count": sum(1 for r in rows if r["severity"] == "SEVERE"),
        "minor_count": sum(1 for r in rows if r["severity"] == "MINOR"),
        "ok_count": sum(1 for r in rows if r["severity"] == "OK"),
        "no_soften_policy_stopped_stories": [
            {"story_id": r["story_id"], "row_index": r.get("row_index"), "clips": r["no_soften_policy_stopped_clips"]}
            for r in rows
            if r.get("no_soften_policy_stopped_clips")
        ],
        "stories": rows,
    }
    (out_dir / "qa_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "qa_report.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["STORY_ID", "ROW", "MP4", "SEVERITY", "TIER3_ESCALATE", "FLAGS", "VISION", "WHISPER"])
        for r in rows:
            w.writerow([
                r["story_id"], r["row_index"], r["mp4_count"], r["severity"], r["tier3_escalate"],
                "; ".join(r["tier1_flags"]), json.dumps(r["tier2_vision"], ensure_ascii=False),
                json.dumps(r["whisper_issues"], ensure_ascii=False),
            ])
    print(json.dumps({k: v for k, v in report.items() if k != "stories"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
