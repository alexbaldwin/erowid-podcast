"""Round-trip the transcript schema."""
import json

import pytest

from pipeline import transcript as ts


VALID = {
    "episode_id": "test-1",
    "title": "Test episode",
    "summary": "A short test.",
    "source": {"adapter": "test", "url": "https://example.com/1", "attribution": "Test"},
    "role_requirements": {
        "primary": {
            "preferred_attributes": ["Soft", "Gentle"],
            "fallback_attributes": ["Even"],
            "avoid_attributes": ["Excitable"],
            "gender_feel": "feminine",
            "age": "any",
        },
        "secondary": {
            "preferred_attributes": ["Easy-going"],
            "avoid_attributes": ["Forward"],
            "gender_feel": "masculine",
            "age": "any",
        },
    },
    "voices_resolved": None,
    "style": {
        "audio_profile": "calm",
        "scene": "bedroom",
        "directors_notes": "slow",
        "sample_context": "soft",
    },
    "segments": [
        {"role": "host", "text": "Welcome."},
        {"role": "primary", "text": "I sat down."},
        {"role": "secondary", "text": "Hello?", "attribution": "my friend"},
    ],
    "music": {"bed_track": "auto"},
}


def test_valid_roundtrip():
    t = ts.validate_dict(VALID)
    assert t.episode_id == "test-1"
    raw = t.model_dump_json()
    t2 = ts.validate_text(raw)
    assert t2 == t


def test_empty_segments_rejected():
    bad = dict(VALID, segments=[])
    with pytest.raises(Exception):
        ts.validate_dict(bad)


def test_empty_segment_text_rejected():
    bad = dict(VALID, segments=[{"role": "host", "text": "   "}])
    with pytest.raises(Exception):
        ts.validate_dict(bad)


def test_voices_resolved_optional():
    t = ts.validate_dict(VALID)
    assert t.voices_resolved is None


def test_voices_resolved_round_trip():
    d = dict(VALID)
    d["voices_resolved"] = {
        "host": {"voice_name": "Vindemiatrix", "role_label": "Host"},
        "primary": {"voice_name": "Achernar", "role_label": "Narrator"},
        "secondary": {"voice_name": "Umbriel", "role_label": "OtherVoice"},
    }
    t = ts.validate_dict(d)
    assert t.voices_resolved.primary.voice_name == "Achernar"


def test_extra_top_level_rejected():
    bad = dict(VALID, unknown_field="boom")
    with pytest.raises(Exception):
        ts.validate_dict(bad)
