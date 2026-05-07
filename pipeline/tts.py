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
- Falls back to progressively smaller prompts when Gemini returns the observed
  500 INTERNAL / no-audio path for a specific chunk, which improves reliability
  on Gemini 3.1 without changing the narrator/reader contract.
- Strips legacy inline audio tags before synthesis. Google's current guidance
  treats markup tags as localized modifiers, not the main control surface, and
  the pipeline now prefers stable style prompts plus punctuation-driven prosody.
- Retries up to RETRIES times with exponential backoff on transient errors
  including the documented "model returns text instead of audio" 500.
- Caches by sha256 of (model + voices + style + chunk_text) so reruns are
  free.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import google.auth
from google import genai
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.genai import types as gtypes

from . import paths, transcript as ts


MODEL_DEFAULT = "gemini-3.1-flash-tts-preview"
PROMPT_TEMPLATE_VERSION = "2026-04-30-fallback-v1"
CHUNK_CHAR_TARGET = 1800        # default paragraph-packed target; can be lowered via env for slow/hanging requests
RETRIES = 4
RETRY_BACKOFF_SECONDS = (2, 4, 8, 16)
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
MODELS_MANIFEST = "models_used.json"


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


@dataclass
class _CloudTtsRestClient:
    """Cloud Text-to-Speech REST client backed by ADC credentials."""

    project: str
    credentials: object
    timeout_seconds: int


def _chunk_char_target() -> int:
    """Allow smaller TTS requests for long-form batches without code edits."""

    raw = os.getenv("GEMINI_TTS_CHUNK_CHAR_TARGET", "").strip()
    if not raw:
        return CHUNK_CHAR_TARGET
    try:
        value = int(raw)
    except ValueError:
        return CHUNK_CHAR_TARGET
    return max(400, value)


def _fallback_models(primary_model: str) -> list[str]:
    """Return primary model plus optional fallback TTS models."""

    raw = os.getenv("GEMINI_TTS_FALLBACK_MODELS", "").strip()
    if not raw:
        return [primary_model]
    out = [primary_model]
    for model in [m.strip() for m in raw.split(",") if m.strip()]:
        if model not in out:
            out.append(model)
    return out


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


def _role_instruction(chunk: _Chunk) -> str:
    if chunk.kind == "host":
        return "Use the show's consistent narrator voice for this brief framing passage."
    return "Use one stable episode-reader voice for this report passage."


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


def _build_compact_prompt(style: ts.Style, chunk: _Chunk) -> str:
    return (
        f"{_role_instruction(chunk)}\n"
        f"{style.audio_profile.strip()}\n"
        f"{style.directors_notes.strip()}\n"
        "Read the transcript exactly as written. Let punctuation carry pauses "
        "and emphasis. Keep one stable delivery and do not add whispers, "
        "extra characters, or non-speech sounds.\n"
        "\nTRANSCRIPT\n"
    )


def _build_minimal_prompt(chunk: _Chunk) -> str:
    return (
        f"{_role_instruction(chunk)}\n"
        "Read the transcript naturally and exactly as written. Keep the voice "
        "steady. Do not read labels or notes aloud.\n"
        "\nTRANSCRIPT\n"
    )


def _trim_prompt_suffix(prompt: str) -> str:
    prompt = prompt.removesuffix("\n#### TRANSCRIPT\n")
    prompt = prompt.removesuffix("\nTRANSCRIPT\n")
    return prompt.strip()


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
        if chars_buffer + line_chars > _chunk_char_target() and lines_buffer:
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
    blob = f"{PROMPT_TEMPLATE_VERSION}\n{model}\n{voice_part}\n{style_part}\n{text_part}"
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


def _iter_prompt_variants(style: ts.Style, chunk: _Chunk, body: str) -> Iterable[tuple[str, str]]:
    yield "full", _build_preamble(style, chunk) + body
    yield "compact", _build_compact_prompt(style, chunk) + body
    yield "minimal", _build_minimal_prompt(chunk) + body


def _iter_cloud_prompt_variants(style: ts.Style, chunk: _Chunk) -> Iterable[tuple[str, str]]:
    yield "compact", _trim_prompt_suffix(_build_compact_prompt(style, chunk))
    yield "minimal", _trim_prompt_suffix(_build_minimal_prompt(chunk))


def _should_simplify_prompt(err: Exception) -> bool:
    text = str(err).lower()
    return (
        "500 internal" in text
        or "http 500" in text
        or "internal error encountered" in text
        or "\"code\": 500" in text
        or "\"status\": \"internal\"" in text
        or "unable to generate audio" in text
        or "violates vertex ai's usage guidelines" in text
        or "support codes: 54702341" in text
        or "contained no audio" in text
        or "timed out" in text
    )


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


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _http_options() -> gtypes.HttpOptions:
    timeout = int(os.environ.get("GEMINI_HTTP_TIMEOUT_SECONDS", "180"))
    return gtypes.HttpOptions(timeout=timeout)


def _has_api_key() -> bool:
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    return bool(api_key) and api_key != "your-key-here"


def _has_adc_hint() -> bool:
    return bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip())


def _vertex_api_key_rejected(err: Exception) -> bool:
    text = str(err).lower()
    return "api keys are not supported by this api" in text


def _developer_daily_quota_exhausted(err: Exception) -> bool:
    text = str(err).lower()
    return (
        "429 resource_exhausted" in text
        and "generate_requests_per_model_per_day" in text
        and "gemini-3.1-flash-tts" in text
    )


def _developer_daily_quota_message(err: Exception) -> str:
    match = re.search(r"\bmodel (?P<model>[\w.\-]+)", str(err), flags=re.IGNORECASE)
    model = match.group("model") if match else "the current TTS model"
    return (
        f"Gemini Developer API daily quota for {model} is exhausted. "
        "Use Vertex AI / Cloud Text-to-Speech for billed throughput or wait "
        "for the quota window to reset."
    )


def _vertex_predict_permission_denied(err: Exception) -> bool:
    text = str(err).lower()
    return (
        "403 permission_denied" in text
        and "aiplatform.endpoints.predict" in text
    )


def _refresh_adc_access_token(credentials) -> str:
    if not getattr(credentials, "valid", False) or not getattr(credentials, "token", None):
        credentials.refresh(GoogleAuthRequest())
    token = getattr(credentials, "token", None)
    if not token:
        raise RuntimeError("ADC credentials did not produce an access token.")
    return token


def _decode_linear16_wav(raw: bytes) -> bytes:
    if raw[:4] != b"RIFF":
        return raw
    with wave.open(io.BytesIO(raw), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != 24000:
            raise RuntimeError(
                "Unexpected Cloud TTS WAV format; expected mono 16-bit 24kHz "
                f"but got {wf.getnchannels()}ch/{wf.getsampwidth()*8}bit/{wf.getframerate()}Hz."
            )
        return wf.readframes(wf.getnframes())


def _cloud_tts_request(
    client: _CloudTtsRestClient,
    *,
    prompt: str,
    text: str,
    voice_name: str,
    model: str,
) -> bytes:
    token = _refresh_adc_access_token(client.credentials)
    body = {
        "input": {
            "prompt": prompt,
            "text": text,
        },
        "voice": {
            "languageCode": "en-US",
            "name": voice_name,
            "modelName": model,
        },
        "audioConfig": {
            "audioEncoding": "LINEAR16",
        },
    }
    req = urllib.request.Request(
        "https://texttospeech.googleapis.com/v1/text:synthesize",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "x-goog-user-project": client.project,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=client.timeout_seconds) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        message = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {message}") from e
    audio_b64 = payload.get("audioContent", "")
    if not audio_b64:
        raise RuntimeError("response contained no audio")
    return _decode_linear16_wav(base64.b64decode(audio_b64))


def _models_manifest_path(episode_id: str, segments_dir: Path = paths.SEGMENTS_DIR) -> Path:
    return segments_dir / episode_id / MODELS_MANIFEST


def _load_models_manifest(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return {}


def _save_models_manifest(path: Path, manifest: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True))


def _client() -> genai.Client | _CloudTtsRestClient:
    if _env_truthy("GOOGLE_GENAI_USE_VERTEXAI"):
        project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        location = os.environ.get("GOOGLE_CLOUD_LOCATION", "").strip()
        if _has_adc_hint() or (project and location and not _has_api_key()):
            if not project or not location:
                raise RuntimeError(
                    "Vertex AI TTS with ADC also requires GOOGLE_CLOUD_PROJECT and "
                    "GOOGLE_CLOUD_LOCATION."
                )
            credentials, _loaded_project = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            return _CloudTtsRestClient(
                project=project,
                credentials=credentials,
                timeout_seconds=int(os.environ.get("GEMINI_HTTP_TIMEOUT_SECONDS", "180")),
            )
        kwargs: dict[str, object] = {
            "vertexai": True,
            "http_options": _http_options(),
        }
        if _has_api_key():
            kwargs["api_key"] = os.environ["GOOGLE_API_KEY"]
            if project:
                kwargs["project"] = project
            if location:
                kwargs["location"] = location
            return genai.Client(**kwargs)
        if not project or not location:
            raise RuntimeError(
                "Vertex AI TTS requires either GOOGLE_API_KEY set to a Google "
                "Cloud key for Vertex AI, or GOOGLE_CLOUD_PROJECT and "
                "GOOGLE_CLOUD_LOCATION with Application Default Credentials."
            )
        kwargs["project"] = project
        kwargs["location"] = location
        return genai.Client(**kwargs)
    if not _has_api_key():
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Edit .env.local with a key from "
            "https://aistudio.google.com/app/apikey, or configure Vertex AI "
            "with GOOGLE_GENAI_USE_VERTEXAI=true and either a Google Cloud API "
            "key or ADC."
        )
    return genai.Client(api_key=os.environ["GOOGLE_API_KEY"], http_options=_http_options())


def render_chunk_with_model(
    client: genai.Client | _CloudTtsRestClient,
    transcript: ts.Transcript,
    chunk: _Chunk,
    *,
    model: str = MODEL_DEFAULT,
) -> tuple[bytes, str]:
    """Send one TTS request with retries and optional model fallback."""
    body = _format_chunk_for_prompt(chunk)
    model_errors: list[tuple[str, Exception]] = []
    fallback_models = _fallback_models(model)
    for model_index, candidate_model in enumerate(fallback_models):
        prompt_variants = (
            list(_iter_cloud_prompt_variants(transcript.style, chunk))
            if isinstance(client, _CloudTtsRestClient)
            else list(_iter_prompt_variants(transcript.style, chunk, body))
        )
        prompt_variant_index = 0
        config = gtypes.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=_build_speech_config(chunk),
        )
        last_err: Optional[Exception] = None
        quota_exhausted = False
        for attempt in range(RETRIES):
            _variant_name, prompt = prompt_variants[prompt_variant_index]
            try:
                if isinstance(client, _CloudTtsRestClient):
                    if chunk.is_multi:
                        raise RuntimeError("Cloud TTS Gemini path currently supports only single-speaker chunks.")
                    return (
                        _cloud_tts_request(
                            client,
                            prompt=prompt,
                            text=body,
                            voice_name=chunk.speakers[0].voice_name,
                            model=candidate_model,
                        ),
                        candidate_model,
                    )
                response = client.models.generate_content(model=candidate_model, contents=prompt, config=config)
                pcm = _extract_pcm(response)
                if pcm:
                    return pcm, candidate_model
                last_err = RuntimeError("response contained no audio (likely the documented text-token 500 path)")
            except Exception as e:  # noqa: BLE001 — Gemini SDK throws a few different shapes
                if not isinstance(client, _CloudTtsRestClient) and getattr(client, "vertexai", False) and _vertex_api_key_rejected(e):
                    raise RuntimeError(
                        "Vertex AI rejected the current API key. AI Studio API keys "
                        "are not supported in Vertex AI. Use a Google Cloud API key "
                        "for Vertex AI or Application Default Credentials."
                    ) from e
                if not isinstance(client, _CloudTtsRestClient) and getattr(client, "vertexai", False) and _vertex_predict_permission_denied(e):
                    raise RuntimeError(
                        "Vertex AI denied aiplatform.endpoints.predict for the "
                        "current principal. Grant the service account or caller "
                        "the Vertex AI User role (roles/aiplatform.user), and "
                        "ensure the Vertex AI API is enabled for the project."
                    ) from e
                last_err = e
            if last_err and _developer_daily_quota_exhausted(last_err):
                quota_exhausted = True
                model_errors.append((candidate_model, last_err))
                if model_index == len(fallback_models) - 1:
                    raise RuntimeError(_developer_daily_quota_message(last_err)) from last_err
                break
            if (
                last_err
                and _should_simplify_prompt(last_err)
                and prompt_variant_index < len(prompt_variants) - 1
            ):
                prompt_variant_index += 1
            if attempt < RETRIES - 1:
                time.sleep(RETRY_BACKOFF_SECONDS[attempt])
        if last_err is not None and not quota_exhausted:
            model_errors.append((candidate_model, last_err))
    tried = ", ".join(f"{m}: {err}" for m, err in model_errors)
    raise RuntimeError(f"TTS failed after trying models [{tried}]")


def render_chunk(
    client: genai.Client | _CloudTtsRestClient,
    transcript: ts.Transcript,
    chunk: _Chunk,
    *,
    model: str = MODEL_DEFAULT,
) -> bytes:
    """Send one TTS request with retries. Returns raw PCM bytes."""
    pcm, _used_model = render_chunk_with_model(client, transcript, chunk, model=model)
    return pcm


def render(
    transcript_path: Path,
    *,
    segments_dir: Path = paths.SEGMENTS_DIR,
    model: str = MODEL_DEFAULT,
    client: Optional[genai.Client | _CloudTtsRestClient] = None,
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
    models_manifest_path = _models_manifest_path(transcript.episode_id, segments_dir)
    models_manifest = _load_models_manifest(models_manifest_path)

    paths_out: list[Path] = []
    for chunk in chunks:
        key = _cache_key(model, transcript, chunk)
        wav_path = out_dir / f"{chunk.index:03d}_{key[:12]}.wav"
        if not wav_path.exists():
            pcm, used_model = render_chunk_with_model(client, transcript, chunk, model=model)
            _write_wav(pcm, wav_path)
            models_manifest[str(chunk.index)] = used_model
        elif str(chunk.index) not in models_manifest:
            models_manifest[str(chunk.index)] = model
        paths_out.append(wav_path)
    _save_models_manifest(models_manifest_path, models_manifest)
    return paths_out


__all__ = [
    "render",
    "render_chunk",
    "render_chunk_with_model",
    "plan_chunks",
    "MODEL_DEFAULT",
    "LEGACY_AUDIO_TAGS",
]
