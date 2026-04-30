"""Attribute-based voice picker for the Gemini TTS voice catalog.

Public API:
    pick(transcript, voices_config, usage) -> VoicesResolved
    apply(transcript_path) -> Transcript          # writes voices_resolved back to disk

Algorithm:
1. Filter voices by hard constraints (gender_feel, age, avoid_attributes,
   exclude host).
2. Score survivors: rank-weighted +5..+1 for preferred match, +1 for fallback,
   minus 2 per usage_count for rotation pressure.
3. Highest score wins; tie-break by hash(episode_id, role).
4. Persist usage for the episode reader only. The fixed show narrator is stable
   across episodes, and the legacy `secondary` role aliases to the reader.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from . import paths, transcript as ts


@dataclass(frozen=True)
class VoiceSpec:
    name: str
    attribute: str
    gender_feel: str
    age: str


def load_voices(path: Path = paths.VOICES_YAML) -> tuple[str, dict[str, VoiceSpec]]:
    raw = yaml.safe_load(path.read_text())
    host = raw["host"]
    voices = {
        name: VoiceSpec(name=name, attribute=v["attribute"], gender_feel=v["gender_feel"], age=v["age"])
        for name, v in raw["voices"].items()
    }
    if host not in voices:
        raise ValueError(f"host voice {host!r} not in voices catalog")
    return host, voices


def load_usage(path: Path = paths.VOICE_USAGE_FILE) -> dict[str, int]:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def save_usage(usage: dict[str, int], path: Path = paths.VOICE_USAGE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(usage, indent=2, sort_keys=True))


def _filter_candidates(
    voices: dict[str, VoiceSpec],
    req: ts.RoleRequirement,
    *,
    exclude: set[str],
) -> list[VoiceSpec]:
    out: list[VoiceSpec] = []
    for v in voices.values():
        if v.name in exclude:
            continue
        if v.attribute in req.avoid_attributes:
            continue
        if req.gender_feel != "any" and v.gender_feel != req.gender_feel:
            continue
        if req.age != "any" and v.age != req.age and v.age != "any":
            continue
        out.append(v)
    return out


def _score(v: VoiceSpec, req: ts.RoleRequirement, usage_count: int) -> int:
    score = 0
    if v.attribute in req.preferred_attributes:
        rank = req.preferred_attributes.index(v.attribute)
        score += max(5 - rank, 1)
    if v.attribute in req.fallback_attributes:
        score += 1
    score -= 2 * usage_count
    return score


def _tiebreak_hash(episode_id: str, role: str, voice_name: str) -> int:
    h = hashlib.sha256(f"{episode_id}|{role}|{voice_name}".encode()).hexdigest()
    return int(h[:8], 16)


def _pick_one(
    voices: dict[str, VoiceSpec],
    req: ts.RoleRequirement,
    usage: dict[str, int],
    *,
    episode_id: str,
    role: str,
    exclude: set[str],
) -> VoiceSpec:
    candidates = _filter_candidates(voices, req, exclude=exclude)
    if not candidates:
        # Soft fallback: relax avoid_attributes, then gender, then everything but host exclusion.
        candidates = [v for v in voices.values() if v.name not in exclude]
        if not candidates:
            raise RuntimeError(f"no voices available for role {role!r}")
    scored = sorted(
        candidates,
        key=lambda v: (-_score(v, req, usage.get(v.name, 0)), _tiebreak_hash(episode_id, role, v.name)),
    )
    return scored[0]


def pick(
    transcript: ts.Transcript,
    *,
    host: str,
    voices: dict[str, VoiceSpec],
    usage: dict[str, int],
) -> ts.VoicesResolved:
    """Resolve voices for a transcript without writing to disk."""
    excl: set[str] = {host}
    reader = _pick_one(
        voices, transcript.role_requirements.primary, usage,
        episode_id=transcript.episode_id, role="primary", exclude=excl,
    )
    return ts.VoicesResolved(
        host=ts.ResolvedVoice(voice_name=host, role_label="Narrator"),
        primary=ts.ResolvedVoice(voice_name=reader.name, role_label="Reader"),
        secondary=ts.ResolvedVoice(voice_name=reader.name, role_label="Reader"),
    )


def apply(
    transcript_path: Path,
    *,
    voices_path: Path = paths.VOICES_YAML,
    usage_path: Path = paths.VOICE_USAGE_FILE,
    force: bool = False,
) -> ts.Transcript:
    """Read a transcript, pick voices if missing, write back, persist usage."""
    transcript = ts.load(transcript_path)
    if transcript.voices_resolved is not None and not force:
        return transcript
    host, voices = load_voices(voices_path)
    usage = load_usage(usage_path)
    transcript.voices_resolved = pick(transcript, host=host, voices=voices, usage=usage)
    # Increment usage for the episode reader only.
    picked = transcript.voices_resolved.primary.voice_name
    usage[picked] = usage.get(picked, 0) + 1
    save_usage(usage, usage_path)
    ts.save(transcript, transcript_path)
    return transcript


def apply_all(transcripts_dir: Path = paths.TRANSCRIPTS_DIR, *, force: bool = False) -> list[ts.Transcript]:
    out: list[ts.Transcript] = []
    for p in sorted(transcripts_dir.glob("*.json")):
        out.append(apply(p, force=force))
    return out


__all__ = ["VoiceSpec", "load_voices", "load_usage", "save_usage", "pick", "apply", "apply_all"]
