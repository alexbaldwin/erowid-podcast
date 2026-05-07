"""Smoke test for the mix stage: synthesize fake narration WAVs and confirm
ffmpeg produces a valid MP3 with an intro-only bed."""
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from pipeline import mix
from pipeline import transcript as ts


def _have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _write_silence_wav(path: Path, duration_s: float = 1.0, rate: int = 24000) -> None:
    """Write a low-amplitude tone — silent inputs trigger psymodel asserts in libmp3lame."""
    import math, struct
    n_frames = int(duration_s * rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        for i in range(n_frames):
            v = int(400 * math.sin(2 * math.pi * 330 * i / rate))
            wf.writeframesraw(struct.pack("<h", v))


@pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg not available")
def test_mix_produces_valid_mp3(tmp_path):
    # Set up tmp segments + bed + transcript, then call mix() with overrides.
    segs_root = tmp_path / "segments"
    eps = tmp_path / "episodes"
    beds = tmp_path / "beds"
    transcripts = tmp_path / "transcripts"
    segs_dir = segs_root / "test-mix-1"
    segs_dir.mkdir(parents=True)
    beds.mkdir()
    transcripts.mkdir()
    eps.mkdir()

    _write_silence_wav(segs_dir / "000_a.wav", 1.5)
    _write_silence_wav(segs_dir / "001_b.wav", 1.5)

    # Make a "bed": MP3 from a low-amplitude tone (real audio, long enough to slice
    # into intro + outro clips)
    bed_wav = beds / "bed.wav"
    import math, struct, wave
    with wave.open(str(bed_wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(44100)
        n = 30 * 44100
        for i in range(n):
            v = int(800 * math.sin(2 * math.pi * 220 * i / 44100))
            wf.writeframesraw(struct.pack("<h", v))
    bed_mp3 = beds / "bed.mp3"
    subprocess.check_call(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(bed_wav),
         "-c:a", "libmp3lame", "-b:a", "96k", str(bed_mp3)]
    )
    bed_wav.unlink()

    t = ts.Transcript(
        episode_id="test-mix-1",
        title="m",
        source=ts.Source(adapter="t", url="https://x"),
        role_requirements=ts.RoleRequirements(
            primary=ts.RoleRequirement(),
            secondary=ts.RoleRequirement(),
        ),
        voices_resolved=ts.VoicesResolved(
            host=ts.ResolvedVoice(voice_name="Vindemiatrix", role_label="Host"),
            primary=ts.ResolvedVoice(voice_name="Achernar", role_label="Narrator"),
            secondary=ts.ResolvedVoice(voice_name="Umbriel", role_label="OtherVoice"),
        ),
        style=ts.Style(audio_profile="x", scene="x", directors_notes="x", sample_context="x"),
        # Two segments so the test creates 2 chunks expected by mix's chunk-count guard.
        segments=[ts.Segment(role="host", text="hi"), ts.Segment(role="host", text="bye")],
    )
    t_path = transcripts / "test-mix-1.json"
    ts.save(t, t_path)

    out = mix.mix(t_path, segments_dir=segs_root, beds_dir=beds, episodes_dir=eps)
    assert out.exists()
    assert out.stat().st_size > 0
    # Verify it parses as MP3
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
        "-of", "default=noprint_wrappers=1:nokey=1", str(out),
    ]).decode().strip()
    assert probe == "mp3"

    duration = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(out),
    ]).decode().strip())
    # The two 1.5 s narration chunks acrossfade to about 2.97 s. With a 10 s
    # intro-only bed, the final runtime should stay close to 13 s, not extend
    # with any post-narration music tail.
    assert 12.5 <= duration <= 13.5
