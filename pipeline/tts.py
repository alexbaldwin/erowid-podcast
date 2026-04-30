"""Gemini 3.1 Flash TTS renderer with stable narrator/reader roles, retry, cache.

Public API:
    render(transcript_path) -> list[Path]    # returns list of segment WAV paths in order

Implementation notes:
- Walks transcript segments and groups adjacent segments into either the fixed
  show narrator ("host") or the episode reader ("primary"/legacy "secondary").
- Legacy `secondary` transcript segments are rendered with the same reader voice
  as `primary`, so the body stays in one consistent per-episode voice.
- Within a group, chunks by ~CHUNK_CHAR_TARGET chars on paragraph boundaries
  to stay under the documented ~3-min/chunk drift threshold.
- Builds Google's recommended five-element prompt (Audio Profile / Scene /
  Director's Notes / Sample Context / Transcript) plus an explicit synthesis
  preamble to avoid PROHIBITED_CONTENT and director-notes-read-aloud.
- Strips legacy inline audio tags before synthesis. Google's current guidance
  treats markup tags as localized modifiers, not the main control surface, and
  the pipeline now prefers stable style prompts plus punctuation-driven prosody.
- Retries up to RETRIES times with exponential backoff on transient errors
  including the documented "model returns text instead of audio" 500.
- Caches by sha256 of (model + voices + style + chunk_text) so reruns are
  free.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from google import genai
from google.genai import types as gtypes

from . import paths, transcript as ts


MODEL_DEFAULT = "gemini-3.1-flash-tts-preview"
CHUNK_CHAR_TARGET = 1800        # paragraph-packed; well under 32k token context, well under ~3-min drift
RETRIES = 3
RETRY_BACKOFF_SECONDS = (2, 4, 8)
LEGACY_AUDIO_TAGS = {
    "amazed",
    "bored",
    "crying",
    "curious",
    "excited",
    "excitedly",
    "extremely fast",
    "gasp",
    "giggles",
    "laugh",
    "laughing",
    "laughs",
    "long pause",
    "medium pause",
    "mischievously",
    "panicked",
    "robotic",
    "sarcasm",
    "sarcastic",
    "scared",
    "serious",
    "short pause",
    "shout",
    "shouting",
    "sigh",
    "sighs",
    "tired",
    "trembling",
    "uhm",
    "very fast",
    "very slow",
    "whisper",
    "whispering",
    "whispers",
}
_AUDIO_TAG_RE = re.compile(r"\[(?P<tag>[^\[\]]+)\]")
_MULTISPACE_RE = re.compile(r"\s{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?…])")


@dataclass
class _Chunk:
    """A single TTS request — one or two voices, ordered text lines."""
    index: int
    kind: str                      # "host" or "body"
    speakers: list[ts.ResolvedVoice]    # 1 or 2; speaker[0] always present
    lines: list[tuple[str, str]]        # [(role_label, line_text), ...]
    raw_chars: int

    @property
    def is_multi(self) -> bool:
        return len(self.speakers) == 2


def _strip_legacy_audio_tags(text: str) -> str:
    """Remove known inline TTS markup so tone stays prompt-driven and stable."""

    def repl(match: re.Match[str]) -> str:
        tag = " ".join(match.group("tag").strip().lower().split())
        return "" if tag in LEGACY_AUDIO_TAGS else match.group(0)

    cleaned = _AUDIO_TAG_RE.sub(repl, text)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def _build_audio_profile(style: ts.Style, chunk: _Chunk) -> str:
    role_line = (
        "The show's consistent narrator, only for brief episode framing."
        if chunk.kind == "host"
        else "The episode reader, reciting the report in one stable voice from start to finish."
    )
    return f"{role_line}\n{style.audio_profile.strip()}"


def _build_preamble(style: ts.Style, chunk: _Chunk) -> str:
    return (
        "Synthesize speech for the transcript below. Do not read section "
        "headings or notes aloud.\n"
        f"\n# AUDIO PROFILE\n{_build_audio_profile(style, chunk)}\n"
        f"\n## THE SCENE\n{style.scene.strip()}\n"
        f"\n### DIRECTOR'S NOTES\n{style.directors_notes.strip()}\n"
        "- Keep the performance semantically aligned with the words on the page.\n"
        "- Let punctuation carry pauses and emphasis.\n"
        "- Keep one stable delivery; do not invent extra characters, whispers, or non-speech sounds.\n"
        f"\n### SAMPLE CONTEXT\n{style.sample_context.strip()}\n"
        "\n#### TRANSCRIPT\n"
    )


def _segment_role_to_label(role: ts.Role, voices: ts.VoicesResolved) -> tuple[str, ts.ResolvedVoice]:
    if role == "host":
        return voices.host.role_label, voices.host
    if role in {"primary", "secondary"}:
        return voices.primary.role_label, voices.primary
    raise ValueError(f"unknown role {role!r}")


def _group_segments(segments: list[ts.Segment]) -> list[list[ts.Segment]]:
    """Group adjacent segments that can share a TTS request.

    Boundary rules:
    - host alone goes in its own group (single-speaker request)
    - primary and secondary segments can be in the same body group together;
      they render as one reader voice
    - a host↔(primary|secondary) transition forces a boundary
    """
    groups: list[list[ts.Segment]] = []
    current: list[ts.Segment] = []
    current_kind: Optional[str] = None  # "host" or "body"

    def kind_of(s: ts.Segment) -> str:
        return "host" if s.role == "host" else "body"

    for s in segments:
        k = kind_of(s)
        if current_kind is None or k == current_kind:
            current.append(s)
            current_kind = k
        else:
            groups.append(current)
            current = [s]
            current_kind = k
    if current:
        groups.append(current)
    return groups


def _chunk_group(group: list[ts.Segment], voices: ts.VoicesResolved, start_index: int) -> list[_Chunk]:
    """Pack group segments into TTS-sized chunks on paragraph boundaries."""
    chunks: list[_Chunk] = []
    speakers_in_group: list[ts.ResolvedVoice] = []
    seen_voice_names: set[str] = set()
    lines_buffer: list[tuple[str, str]] = []
    chars_buffer = 0

    def flush() -> None:
        nonlocal lines_buffer, chars_buffer, speakers_in_group, seen_voice_names
        if not lines_buffer:
            return
        chunks.append(_Chunk(
            index=start_index + len(chunks),
            kind="host" if group and group[0].role == "host" else "body",
            speakers=list(speakers_in_group),
            lines=lines_buffer,
            raw_chars=chars_buffer,
        ))
        lines_buffer = []
        chars_buffer = 0
        # carry speakers across the group so voice identity stays stable inside
        # one chunked block; we don't reset speakers_in_group/seen_voice_names

    # First pass: figure out group's voice set
    for s in group:
        label, voice = _segment_role_to_label(s.role, voices)
        if voice.voice_name not in seen_voice_names:
            seen_voice_names.add(voice.voice_name)
            speakers_in_group.append(voice)

    for s in group:
        label, _voice = _segment_role_to_label(s.role, voices)
        text = _strip_legacy_audio_tags(s.text.strip())
        line_chars = len(label) + 2 + len(text) + 1
        if chars_buffer + line_chars > CHUNK_CHAR_TARGET and lines_buffer:
            flush()
        lines_buffer.append((label, text))
        chars_buffer += line_chars
    flush()
    return chunks


def plan_chunks(transcript: ts.Transcript) -> list[_Chunk]:
    if transcript.voices_resolved is None:
        raise ValueError("transcript.voices_resolved must be set before TTS (run voice-select)")
    chunks: list[_Chunk] = []
    for group in _group_segments(transcript.segments):
        chunks.extend(_chunk_group(group, transcript.voices_resolved, start_index=len(chunks)))
    return chunks


def _cache_key(model: str, transcript: ts.Transcript, chunk: _Chunk) -> str:
    voice_part = json.dumps(
        [(s.role_label, s.voice_name) for s in chunk.speakers],
        sort_keys=True,
    )
    style_part = transcript.style.model_dump_json()
    text_part = "\n".join(f"{lbl}: {txt}" for lbl, txt in chunk.lines)
    blob = f"{model}\n{voice_part}\n{style_part}\n{text_part}"
    return hashlib.sha256(blob.encode()).hexdigest()


def _build_speech_config(chunk: _Chunk) -> gtypes.SpeechConfig:
    if chunk.is_multi:
        return gtypes.SpeechConfig(
            multi_speaker_voice_config=gtypes.MultiSpeakerVoiceConfig(
                speaker_voice_configs=[
                    gtypes.SpeakerVoiceConfig(
                        speaker=s.role_label,
                        voice_config=gtypes.VoiceConfig(
                            prebuilt_voice_config=gtypes.PrebuiltVoiceConfig(voice_name=s.voice_name),
                        ),
                    )
                    for s in chunk.speakers
                ]
            )
        )
    only = chunk.speakers[0]
    return gtypes.SpeechConfig(
        voice_config=gtypes.VoiceConfig(
            prebuilt_voice_config=gtypes.PrebuiltVoiceConfig(voice_name=only.voice_name),
        ),
    )


def _format_chunk_for_prompt(chunk: _Chunk) -> str:
    if chunk.is_multi:
        return "\n".join(f"{lbl}: {txt}" for lbl, txt in chunk.lines)
    # single-speaker: drop labels, just the text — labeled form still works but
    # is unnecessary noise.
    return "\n\n".join(txt for _lbl, txt in chunk.lines)


def _extract_pcm(response) -> Optional[bytes]:
    """Return PCM bytes from a generate_content response, or None if missing."""
    try:
        candidate = response.candidates[0]
    except (AttributeError, IndexError):
        return None
    for part in getattr(candidate.content, "parts", []) or []:
        inline = getattr(part, "inline_data", None)
        if inline and inline.data:
            mime = getattr(inline, "mime_type", "") or ""
            if mime.startswith("audio/"):
                return inline.data
    return None


def _write_wav(pcm: bytes, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dest), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm)


def _client() -> genai.Client:
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key or api_key == "your-key-here":
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Edit .env.local with a key from "
            "https://aistudio.google.com/app/apikey"
        )
    return genai.Client(api_key=api_key)


def render_chunk(
    client: genai.Client,
    transcript: ts.Transcript,
    chunk: _Chunk,
    *,
    model: str = MODEL_DEFAULT,
) -> bytes:
    """Send one TTS request with retries. Returns raw PCM bytes."""
    preamble = _build_preamble(transcript.style, chunk)
    body = _format_chunk_for_prompt(chunk)
    prompt = preamble + body
    config = gtypes.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=_build_speech_config(chunk),
    )
    last_err: Optional[Exception] = None
    for attempt in range(RETRIES):
        try:
            response = client.models.generate_content(model=model, contents=prompt, config=config)
            pcm = _extract_pcm(response)
            if pcm:
                return pcm
            last_err = RuntimeError("response contained no audio (likely the documented text-token 500 path)")
        except Exception as e:  # noqa: BLE001 — Gemini SDK throws a few different shapes
            last_err = e
        if attempt < RETRIES - 1:
            time.sleep(RETRY_BACKOFF_SECONDS[attempt])
    raise RuntimeError(f"TTS failed after {RETRIES} attempts: {last_err}")


def render(
    transcript_path: Path,
    *,
    segments_dir: Path = paths.SEGMENTS_DIR,
    model: str = MODEL_DEFAULT,
    client: Optional[genai.Client] = None,
) -> list[Path]:
    """Render every chunk for a transcript. Returns ordered list of WAV paths.

    Idempotent: chunks whose cache key already has a WAV on disk are skipped.
    """
    transcript = ts.load(transcript_path)
    chunks = plan_chunks(transcript)
    if client is None:
        client = _client()

    out_dir = segments_dir / transcript.episode_id
    out_dir.mkdir(parents=True, exist_ok=True)

    paths_out: list[Path] = []
    for chunk in chunks:
        key = _cache_key(model, transcript, chunk)
        wav_path = out_dir / f"{chunk.index:03d}_{key[:12]}.wav"
        if not wav_path.exists():
            pcm = render_chunk(client, transcript, chunk, model=model)
            _write_wav(pcm, wav_path)
        paths_out.append(wav_path)
    return paths_out


__all__ = ["render", "render_chunk", "plan_chunks", "MODEL_DEFAULT", "LEGACY_AUDIO_TAGS"]
