"""Write ID3 tags onto the final MP3 from the transcript metadata."""
from __future__ import annotations

import json
from pathlib import Path

import yaml
from mutagen.id3 import ID3, TIT2, TPE1, TALB, COMM, TRCK, TXXX, ID3NoHeaderError

from . import paths, transcript as ts
from .tts import MODEL_DEFAULT, MODELS_MANIFEST


SHOW_ARTIST = "Erowid Sleep Archive"
SHOW_ALBUM = "Erowid Trip Reports"


def _bed_attribution(beds_manifest: Path = paths.BEDS_MANIFEST) -> str:
    if not beds_manifest.exists():
        return "Music: ws4kp-music collection by netbymatt — https://github.com/netbymatt/ws4kp-music"
    raw = yaml.safe_load(beds_manifest.read_text())
    return raw.get("attribution", "")


def tag(
    transcript_path: Path,
    *,
    episodes_dir: Path = paths.EPISODES_DIR,
    bed_track_name: str | None = None,
    tts_model_text: str | None = None,
) -> Path:
    transcript = ts.load(transcript_path)
    mp3 = episodes_dir / f"{transcript.episode_id}.mp3"
    if not mp3.exists():
        raise FileNotFoundError(f"episode MP3 not found: {mp3}")

    try:
        tags = ID3(mp3)
    except ID3NoHeaderError:
        tags = ID3()

    tags.delall("TIT2")
    tags.delall("TPE1")
    tags.delall("TALB")
    tags.delall("COMM")
    tags.delall("TRCK")
    tags.delall("TXXX:source_url")
    tags.delall("TXXX:voices_resolved")
    tags.delall("TXXX:tts_model")
    tags.delall("TXXX:bed_track")

    tags.add(TIT2(encoding=3, text=transcript.title))
    tags.add(TPE1(encoding=3, text=SHOW_ARTIST))
    tags.add(TALB(encoding=3, text=SHOW_ALBUM))

    bed_line = bed_track_name or "auto"
    comment_lines = [
        transcript.summary or "",
        f"Source: {transcript.source.url}",
        transcript.source.attribution or "",
        _bed_attribution(),
        f"Bed track: {bed_line}",
    ]
    tags.add(COMM(encoding=3, lang="eng", desc="", text="\n".join(filter(None, comment_lines))))

    # Use last digits of episode_id as track number if it's all-numeric, else 1.
    digits = "".join(c for c in transcript.episode_id if c.isdigit())
    track_no = digits[-4:] if digits else "1"
    tags.add(TRCK(encoding=3, text=track_no))

    tags.add(TXXX(encoding=3, desc="source_url", text=transcript.source.url))
    if transcript.voices_resolved:
        voices_blob = json.dumps({
            "host": transcript.voices_resolved.host.voice_name,
            "primary": transcript.voices_resolved.primary.voice_name,
            "secondary": transcript.voices_resolved.secondary.voice_name,
        })
        tags.add(TXXX(encoding=3, desc="voices_resolved", text=voices_blob))
    models_text = tts_model_text or MODEL_DEFAULT
    models_manifest = paths.SEGMENTS_DIR / transcript.episode_id / MODELS_MANIFEST
    if tts_model_text is None and models_manifest.exists():
        try:
            used = sorted(set(json.loads(models_manifest.read_text()).values()))
        except json.JSONDecodeError:
            used = []
        if used:
            models_text = ", ".join(used)
    tags.add(TXXX(encoding=3, desc="tts_model", text=models_text))
    tags.add(TXXX(encoding=3, desc="bed_track", text=bed_line))

    tags.save(mp3, v2_version=3)
    return mp3


__all__ = ["tag"]
