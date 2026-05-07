"""Round-trip ID3 tags through mutagen."""
import json
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from mutagen.id3 import ID3

from pipeline import tag, transcript as ts


def _have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


@pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg not available")
def test_tag_writes_metadata(tmp_path):
    eps = tmp_path / "episodes"
    transcripts = tmp_path / "transcripts"
    eps.mkdir()
    transcripts.mkdir()

    # Make a tiny silent MP3 to tag
    wav = tmp_path / "silence.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * 44100)
    mp3 = eps / "tag-1.mp3"
    subprocess.check_call(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "96k", str(mp3)]
    )

    t = ts.Transcript(
        episode_id="tag-1",
        title="Test Title",
        summary="A short test.",
        source=ts.Source(adapter="t", url="https://example.com/1", attribution="Test attribution"),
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
        segments=[ts.Segment(role="host", text="hi")],
    )
    t_path = transcripts / "tag-1.json"
    ts.save(t, t_path)

    out = tag.tag(t_path, episodes_dir=eps, bed_track_name="Crisp day.mp3")
    assert out.exists()

    tags = ID3(out)
    assert tags.getall("TIT2")[0].text[0] == "Test Title"
    voices_tag = tags.getall("TXXX:voices_resolved")
    assert voices_tag and "Achernar" in voices_tag[0].text[0]
    bed_tag = tags.getall("TXXX:bed_track")
    assert bed_tag[0].text[0] == "Crisp day.mp3"


@pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg not available")
def test_tag_reads_models_manifest(tmp_path, monkeypatch):
    eps = tmp_path / "episodes"
    transcripts = tmp_path / "transcripts"
    segments = tmp_path / "segments"
    eps.mkdir()
    transcripts.mkdir()
    (segments / "tag-2").mkdir(parents=True)

    wav = tmp_path / "silence.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * 44100)
    mp3 = eps / "tag-2.mp3"
    subprocess.check_call(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "96k", str(mp3)]
    )

    t = ts.Transcript(
        episode_id="tag-2",
        title="Manifest Title",
        summary="A short test.",
        source=ts.Source(adapter="t", url="https://example.com/2", attribution="Test attribution"),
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
        segments=[ts.Segment(role="host", text="hi")],
    )
    t_path = transcripts / "tag-2.json"
    ts.save(t, t_path)
    (segments / "tag-2" / "models_used.json").write_text(json.dumps({
        "0": "gemini-3.1-flash-tts-preview",
        "1": "gemini-2.5-pro-tts",
        "2": "gemini-2.5-pro-tts",
    }))
    monkeypatch.setattr(tag.paths, "SEGMENTS_DIR", segments)

    out = tag.tag(t_path, episodes_dir=eps, bed_track_name="Crisp day.mp3")

    tags = ID3(out)
    tts_model_tag = tags.getall("TXXX:tts_model")
    assert tts_model_tag[0].text[0] == "gemini-2.5-pro-tts, gemini-3.1-flash-tts-preview"
