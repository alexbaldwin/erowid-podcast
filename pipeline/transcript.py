"""Generic transcript.json schema — the contract between adapters and the core."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


Role = Literal["host", "primary", "secondary"]
GenderFeel = Literal["feminine", "masculine", "any"]
AgeBucket = Literal["any", "youthful", "mature"]


class Source(BaseModel):
    model_config = ConfigDict(extra="allow")
    adapter: str
    url: str
    attribution: str = ""


class RoleRequirement(BaseModel):
    preferred_attributes: list[str] = Field(default_factory=list)
    fallback_attributes: list[str] = Field(default_factory=list)
    avoid_attributes: list[str] = Field(default_factory=list)
    gender_feel: GenderFeel = "any"
    age: AgeBucket = "any"


class RoleRequirements(BaseModel):
    primary: RoleRequirement
    secondary: RoleRequirement


class ResolvedVoice(BaseModel):
    voice_name: str
    role_label: str


class VoicesResolved(BaseModel):
    host: ResolvedVoice
    primary: ResolvedVoice
    secondary: ResolvedVoice


class Style(BaseModel):
    audio_profile: str
    scene: str
    directors_notes: str
    sample_context: str


class Segment(BaseModel):
    role: Role
    text: str
    attribution: Optional[str] = None

    @field_validator("text")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("segment text must be non-empty")
        return v


class MusicConfig(BaseModel):
    bed_track: str = "auto"


class Transcript(BaseModel):
    """The generic transcript schema. Adapters produce this; the core consumes it."""
    model_config = ConfigDict(extra="forbid")

    episode_id: str
    title: str
    summary: str = ""
    source: Source
    role_requirements: RoleRequirements
    voices_resolved: Optional[VoicesResolved] = None
    style: Style
    segments: list[Segment]
    music: MusicConfig = Field(default_factory=MusicConfig)
    unsuitable: bool = False
    unsuitable_reason: Optional[str] = None

    @field_validator("segments")
    @classmethod
    def _has_segments(cls, v: list[Segment]) -> list[Segment]:
        if not v:
            raise ValueError("transcript must have at least one segment")
        return v


def load(path: Path) -> Transcript:
    return Transcript.model_validate_json(path.read_text())


def save(transcript: Transcript, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(transcript.model_dump_json(indent=2, exclude_none=True))


def validate_text(raw: str) -> Transcript:
    """Validate a JSON string and return the Transcript instance."""
    return Transcript.model_validate_json(raw)


def validate_dict(d: dict) -> Transcript:
    return Transcript.model_validate(d)


__all__ = [
    "Transcript",
    "Source",
    "RoleRequirement",
    "RoleRequirements",
    "ResolvedVoice",
    "VoicesResolved",
    "Style",
    "Segment",
    "MusicConfig",
    "Role",
    "GenderFeel",
    "AgeBucket",
    "load",
    "save",
    "validate_text",
    "validate_dict",
]
