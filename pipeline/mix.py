"""ffmpeg-driven audio mix.

Final design: a single continuous music bed throughout the episode at a low
volume, with a shaped volume curve at the edges. NO sidechain ducking — the
bed level during narration is static so it doesn't pump.

Volume curve (t = seconds from episode start):
  0–2 s   : bed fades from 0% to BED_HIGH_VOL (50%)
  2–6 s   : bed holds at BED_HIGH_VOL (the brief "intro" moment)
  6–10 s  : bed fades from BED_HIGH_VOL down to BED_LOW_VOL (15%)
  10 s    : narrator starts on top of the bed
  ...     : narrator plays clean over BED_LOW_VOL throughout
  +3 s    : after narrator ends, bed continues at BED_LOW_VOL
  +5 s    : bed fades from BED_LOW_VOL to 0%

Public API:
    mix(transcript_path) -> Path    # returns final episode MP3 path
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import paths, transcript as ts


# Volume tunables (linear amplitude — 1.0 = unity)
BED_HIGH_VOL = 0.5      # peak intro volume
BED_LOW_VOL = 0.15      # static level during narration

# Time tunables (seconds)
INTRO_FADE_IN_S = 2.0   # 0% → 50%
INTRO_HOLD_S = 4.0      # hold 50%
INTRO_DUCK_S = 4.0      # 50% → 15%
PRE_NARR_S = INTRO_FADE_IN_S + INTRO_HOLD_S + INTRO_DUCK_S    # narration starts at this offset
POST_NARR_HOLD_S = 3.0  # bed at 15% after narration ends
POST_NARR_FADE_S = 5.0  # bed 15% → 0% at the very end
POST_NARR_S = POST_NARR_HOLD_S + POST_NARR_FADE_S
NARR_TARGET_LUFS = -16.0


def _which_ffmpeg() -> str:
    p = shutil.which("ffmpeg")
    if not p:
        raise RuntimeError("ffmpeg not found on PATH; install via `brew install ffmpeg`")
    return p


def _which_ffprobe() -> str:
    p = shutil.which("ffprobe")
    if not p:
        raise RuntimeError("ffprobe not found on PATH; install via `brew install ffmpeg`")
    return p


def _list_segments(episode_id: str, segments_dir: Path = paths.SEGMENTS_DIR) -> list[Path]:
    """Return ordered chunks for an episode.

    Cache filenames are `NNN_<keyprefix>.wav`. If multiple files share the same
    NNN (e.g., one produced under 3.1 Flash and one under 2.5 Flash), keep only
    the most recently modified — that's the chunk most likely to match the latest
    TTS run.
    """
    d = segments_dir / episode_id
    if not d.exists():
        raise FileNotFoundError(f"no segments for {episode_id}: {d} missing")
    files = list(d.glob("*.wav"))
    if not files:
        raise FileNotFoundError(f"no WAV segments in {d}")
    by_index: dict[str, Path] = {}
    for p in files:
        idx = p.name.split("_", 1)[0]
        if idx not in by_index or p.stat().st_mtime > by_index[idx].stat().st_mtime:
            by_index[idx] = p
    return [by_index[k] for k in sorted(by_index.keys())]


def _list_beds(beds_dir: Path = paths.BEDS_DIR) -> list[Path]:
    files = sorted(beds_dir.glob("*.mp3"))
    if not files:
        raise FileNotFoundError(f"no bed tracks in {beds_dir}; run scripts/fetch_beds.py")
    return files


def pick_bed(episode_id: str, beds_dir: Path = paths.BEDS_DIR) -> Path:
    beds = _list_beds(beds_dir)
    h = int(hashlib.sha256(episode_id.encode()).hexdigest()[:8], 16)
    return beds[h % len(beds)]


def _ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output([
        _which_ffprobe(), "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    return float(json.loads(out)["format"]["duration"])


def _concat_narration(segments: list[Path], dest: Path) -> None:
    """Concat segment WAVs with a 30 ms equal-power crossfade between each pair."""
    if len(segments) == 1:
        subprocess.check_call([
            _which_ffmpeg(), "-y", "-loglevel", "error",
            "-i", str(segments[0]),
            "-c:a", "pcm_s16le", "-ar", "24000", "-ac", "1",
            str(dest),
        ])
        return

    inputs: list[str] = []
    for s in segments:
        inputs += ["-i", str(s)]
    parts: list[str] = []
    prev = "[0:a]"
    for i in range(1, len(segments)):
        out_label = f"[a{i:03d}]"
        parts.append(f"{prev}[{i}:a]acrossfade=d=0.03:c1=tri:c2=tri{out_label}")
        prev = out_label
    filter_complex = ";".join(parts)
    subprocess.check_call([
        _which_ffmpeg(), "-y", "-loglevel", "error",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", prev,
        "-c:a", "pcm_s16le", "-ar", "24000", "-ac", "1",
        str(dest),
    ])


def _build_bed_curve(bed_mp3: Path, total_dur: float, vol_expr: str, dest_wav: Path) -> None:
    """Pass 1: render the bed at a clean 44.1k mono WAV with the volume curve baked in."""
    subprocess.check_call([
        _which_ffmpeg(), "-y", "-loglevel", "error",
        "-stream_loop", "-1", "-i", str(bed_mp3),
        "-t", f"{total_dur:.3f}",
        "-af",
        f"aresample=44100,loudnorm=I=-22:TP=-2:LRA=8,volume='{vol_expr}':eval=frame",
        "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
        str(dest_wav),
    ])


def _build_narration_padded(narration_wav: Path, total_dur: float, dest_wav: Path) -> None:
    """Pass 2: render narration to a fixed-length WAV with leading PRE_NARR_S silence
    and trailing silence to total_dur, normalized to NARR_TARGET_LUFS."""
    subprocess.check_call([
        _which_ffmpeg(), "-y", "-loglevel", "error",
        "-i", str(narration_wav),
        "-af",
        (
            f"aresample=44100,loudnorm=I={NARR_TARGET_LUFS}:TP=-1.5:LRA=11,"
            f"adelay={int(PRE_NARR_S*1000)}|{int(PRE_NARR_S*1000)},"
            f"apad=whole_dur={total_dur:.3f}"
        ),
        "-t", f"{total_dur:.3f}",
        "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
        str(dest_wav),
    ])


def _build_episode(narration_wav: Path, bed_mp3: Path, dest_mp3: Path) -> None:
    """Mix narration on top of a continuous low-volume bed with a shaped curve.

    Three-pass design (avoids ffmpeg timestamp-drift issues seen with
    loudnorm+adelay+apad+amix in a single graph):
        1. Render bed.wav: looped bed + loudnorm + volume curve
        2. Render narr.wav: narration + loudnorm + leading/trailing silence
        3. Mix bed.wav + narr.wav → final MP3
    """
    nar_dur = _ffprobe_duration(narration_wav)
    total = PRE_NARR_S + nar_dur + POST_NARR_S

    t1 = INTRO_FADE_IN_S
    t2 = t1 + INTRO_HOLD_S
    t3 = t2 + INTRO_DUCK_S
    t4 = t3 + nar_dur + POST_NARR_HOLD_S
    t5 = t4 + POST_NARR_FADE_S

    vol_expr = (
        f"if(lt(t,{t1}),{BED_HIGH_VOL}*t/{t1},"
        f"if(lt(t,{t2}),{BED_HIGH_VOL},"
        f"if(lt(t,{t3}),{BED_HIGH_VOL}-({BED_HIGH_VOL}-{BED_LOW_VOL})*(t-{t2})/{INTRO_DUCK_S},"
        f"if(lt(t,{t4}),{BED_LOW_VOL},"
        f"if(lt(t,{t5}),{BED_LOW_VOL}*(1-(t-{t4})/{POST_NARR_FADE_S}),"
        f"0)))))"
    )

    with tempfile.TemporaryDirectory(prefix="erowid-mix-") as tmpdir:
        bed_wav = Path(tmpdir) / "bed.wav"
        narr_wav = Path(tmpdir) / "narr.wav"
        _build_bed_curve(bed_mp3, total, vol_expr, bed_wav)
        _build_narration_padded(narration_wav, total, narr_wav)

        # Final mix: two same-length WAVs, no normalization, encode MP3.
        subprocess.check_call([
            _which_ffmpeg(), "-y", "-loglevel", "error",
            "-i", str(narr_wav),
            "-i", str(bed_wav),
            "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=longest:normalize=0[out]",
            "-map", "[out]",
            "-c:a", "libmp3lame", "-b:a", "96k", "-ac", "1", "-ar", "44100",
            str(dest_mp3),
        ])


def mix(
    transcript_path: Path,
    *,
    segments_dir: Path = paths.SEGMENTS_DIR,
    beds_dir: Path = paths.BEDS_DIR,
    episodes_dir: Path = paths.EPISODES_DIR,
) -> Path:
    from . import tts as tts_mod  # local to avoid pulling google-genai at import time

    transcript = ts.load(transcript_path)
    episode_id = transcript.episode_id
    needed = len(tts_mod.plan_chunks(transcript))
    segs = _list_segments(episode_id, segments_dir)
    if len(segs) < needed:
        raise RuntimeError(
            f"{episode_id}: only {len(segs)}/{needed} chunks rendered. "
            f"Run `pipeline tts --transcript {transcript_path}` to finish before mixing."
        )
    bed = (
        pick_bed(episode_id, beds_dir)
        if transcript.music.bed_track == "auto"
        else (beds_dir / transcript.music.bed_track)
    )
    if not bed.exists():
        raise FileNotFoundError(f"bed track not found: {bed}")

    episodes_dir.mkdir(parents=True, exist_ok=True)
    dest = episodes_dir / f"{episode_id}.mp3"

    with tempfile.TemporaryDirectory(prefix="erowid-mix-") as tmpdir:
        narration_wav = Path(tmpdir) / "narration.wav"
        _concat_narration(segs, narration_wav)
        _build_episode(narration_wav, bed, dest)

    return dest


__all__ = ["mix", "pick_bed"]
