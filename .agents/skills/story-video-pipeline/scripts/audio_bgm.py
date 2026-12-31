"""Automated FFmpeg 15-second cinematic suspense BGM post-mixer with sidechain ducking.
- Lossless video stream copy (-c:v copy) — zero visual quality degradation, ~0.5s per clip.
- Smart per-tag audio calibration:
  * BIG_SCREEN: selects bgm_suspense_led_hit10s.wav (extra subtle reveal hit at 10.0s + sting at 14.25s).
  * COVERT_PA1 / COVERT_PA2: lowers BGM bed (0.11) with sensitive sidechain threshold (0.014) so ultra-quiet
    whispers are never masked.
  * _intense clips (01-03 on non-covert confrontation hooks): adds gentle vocal clarity EQ (+1.5dB @ 3.2kHz)
    and light compression (ratio 2.0) for crisp dramatic presence.
  * Standard expressive clips: pure untouched dialogue with smooth sidechain ducking (zero dead air).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Iterable

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
BGM_ASSETS_DIR = SKILL_DIR / "assets" / "bgm"

STANDARD_TRACKS = [
    "bgm_suspense_c2_94bpm.wav",
    "bgm_suspense_d2_100bpm.wav",
    "bgm_suspense_eb2_90bpm.wav",
    "bgm_suspense_a1_98bpm.wav",
    "bgm_suspense_f2_104bpm.wav",
]
LED_HIT10S_TRACK = "bgm_suspense_led_hit10s.wav"


def _get_ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def select_bgm_track(hook_tags: Iterable[str], story_num: int, clip_idx: int) -> Path | None:
    """Pick the matching 15s suspense track from assets/bgm."""
    if not BGM_ASSETS_DIR.exists():
        return None
    tags_u = {str(t).strip().upper() for t in (hook_tags or []) if str(t).strip()}
    if "BIG_SCREEN" in tags_u:
        cand = BGM_ASSETS_DIR / LED_HIT10S_TRACK
        if cand.exists():
            return cand
    avail = [BGM_ASSETS_DIR / fn for fn in STANDARD_TRACKS if (BGM_ASSETS_DIR / fn).exists()]
    if not avail:
        avail = sorted(BGM_ASSETS_DIR.glob("*.wav"))
    if not avail:
        return None
    return avail[(int(story_num) + int(clip_idx)) % len(avail)]


def mix_bgm_in_place(
    mp4_path: Path,
    *,
    hook_tags: Iterable[str] = (),
    story_num: int = 0,
    clip_idx: int = 1,
    is_intense: bool = False,
    is_covert_override: bool | None = None,
    raw_backup_dir: Path | None = None,
) -> tuple[bool, str]:
    """Mix 15s suspense BGM into mp4_path in-place (preserving optional raw backup in raw_backup_dir).

    Returns (mixed_ok, info_message). Never deletes mp4_path on failure.
    """
    if not mp4_path.exists() or mp4_path.stat().st_size < 50_000:
        return False, "missing_or_tiny_mp4"

    bgm_path = select_bgm_track(hook_tags, story_num, clip_idx)
    if bgm_path is None or not bgm_path.exists():
        return False, "no_bgm_assets"

    tags_u = {str(t).strip().upper() for t in (hook_tags or []) if str(t).strip()}
    is_covert = bool(is_covert_override) if is_covert_override is not None else bool(tags_u & {"COVERT_PA1", "COVERT_PA2"})

    src_for_mix = mp4_path
    if raw_backup_dir is not None:
        raw_backup_dir.mkdir(parents=True, exist_ok=True)
        raw_dst = raw_backup_dir / mp4_path.name
        if not raw_dst.exists():
            shutil.copy2(mp4_path, raw_dst)
        src_for_mix = raw_dst

    ffmpeg = _get_ffmpeg_exe()
    tmp_out = mp4_path.parent / f"{mp4_path.stem}.bgm_tmp.mp4"

    if is_covert:
        # Whisper-safe covert mix: very gentle bed + low sidechain threshold so breathy whisper stays crystal clear
        dlg_chain = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,asplit=2[dlg_mix][dlg_sc]"
        bgm_vol = "0.11"
        sc_thresh = "0.014"
        sc_ratio = "5.5"
    elif is_intense:
        # Calibrated _intense mix: +1.5dB vocal clarity @ 3.2kHz + gentle compression
        dlg_chain = (
            "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            "equalizer=f=3200:t=q:w=1.2:g=1.5,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=18:release=160:makeup=1.0,"
            "asplit=2[dlg_mix][dlg_sc]"
        )
        bgm_vol = "0.22"
        sc_thresh = "0.03"
        sc_ratio = "4.5"
    else:
        dlg_chain = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,asplit=2[dlg_mix][dlg_sc]"
        bgm_vol = "0.21"
        sc_thresh = "0.03"
        sc_ratio = "4.5"

    fc = (
        f"[0:a]{dlg_chain};"
        f"[1:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,volume={bgm_vol}[bgm_lvl];"
        f"[bgm_lvl][dlg_sc]sidechaincompress=threshold={sc_thresh}:ratio={sc_ratio}:attack=25:release=260:makeup=1[bgm_duck];"
        "[dlg_mix][bgm_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
    )

    try:
        proc = subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src_for_mix),
                "-i", str(bgm_path),
                "-filter_complex", fc,
                "-map", "0:v:0",
                "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                "-shortest",
                str(tmp_out),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 100_000:
            if tmp_out.exists():
                tmp_out.unlink(missing_ok=True)
            return False, f"ffmpeg_err:{(proc.stderr or '')[:160]}"
        shutil.move(str(tmp_out), str(mp4_path))
        return True, f"bgm={bgm_path.name},vol={bgm_vol},intense={is_intense},covert={is_covert}"
    except Exception as exc:
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
        return False, f"exc:{str(exc)[:160]}"
