"""Centralized path layout for the project."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
DATA = ROOT / "data"

RAW_DIR = DATA / "raw"
WORKLIST_DIR = DATA / "worklist"
TRANSCRIPTS_DIR = DATA / "transcripts"
VOICE_USAGE_FILE = DATA / "voice_usage.json"

AUDIO_DIR = DATA / "audio"
BEDS_DIR = AUDIO_DIR / "beds"
SEGMENTS_DIR = AUDIO_DIR / "segments"
EPISODES_DIR = AUDIO_DIR / "episodes"

VOICES_YAML = CONFIG / "voices.yaml"
STYLE_DEFAULTS_YAML = CONFIG / "style_defaults.yaml"
SUBSTANCES_YAML = CONFIG / "substances.yaml"
BEDS_MANIFEST = CONFIG / "beds.yaml"


def ensure_dirs() -> None:
    for d in (RAW_DIR, WORKLIST_DIR, TRANSCRIPTS_DIR, BEDS_DIR, SEGMENTS_DIR, EPISODES_DIR):
        d.mkdir(parents=True, exist_ok=True)
