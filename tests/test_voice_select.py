"""Voice picker: fixed narrator + rotating reader."""
from pathlib import Path

import pytest

from pipeline import transcript as ts, voice_select as vs


def make_transcript(episode_id: str, primary_pref: list[str], secondary_pref: list[str],
                    primary_gender="any", secondary_gender="any") -> ts.Transcript:
    return ts.Transcript(
        episode_id=episode_id,
        title="t",
        source=ts.Source(adapter="test", url="https://example.com"),
        role_requirements=ts.RoleRequirements(
            primary=ts.RoleRequirement(
                preferred_attributes=primary_pref,
                avoid_attributes=["Excitable", "Lively", "Forward", "Bright", "Upbeat"],
                gender_feel=primary_gender,
            ),
            secondary=ts.RoleRequirement(
                preferred_attributes=secondary_pref,
                avoid_attributes=["Excitable", "Forward"],
                gender_feel=secondary_gender,
            ),
        ),
        style=ts.Style(audio_profile="x", scene="x", directors_notes="x", sample_context="x"),
        segments=[ts.Segment(role="host", text="hi")],
    )


def voices_fixture():
    """Reload the real catalog for matching tests."""
    return vs.load_voices()


def test_host_excluded_from_picks():
    host, voices = voices_fixture()
    t = make_transcript("e1", ["Soft", "Gentle"], ["Easy-going"])
    resolved = vs.pick(t, host=host, voices=voices, usage={})
    assert resolved.host.voice_name == host
    assert resolved.primary.voice_name != host
    assert resolved.secondary.voice_name != host


def test_secondary_aliases_primary_reader():
    host, voices = voices_fixture()
    t = make_transcript("e1", ["Soft"], ["Soft"])  # both want same attribute
    resolved = vs.pick(t, host=host, voices=voices, usage={})
    assert resolved.primary.voice_name == resolved.secondary.voice_name
    assert resolved.primary.role_label == "Reader"
    assert resolved.secondary.role_label == "Reader"


def test_avoid_attributes_filter():
    host, voices = voices_fixture()
    t = make_transcript("e1", ["Soft", "Gentle", "Smooth"], ["Easy-going"])
    resolved = vs.pick(t, host=host, voices=voices, usage={})
    primary_voice = voices[resolved.primary.voice_name]
    assert primary_voice.attribute not in {"Excitable", "Lively", "Forward", "Bright", "Upbeat"}


def test_gender_filter_applied():
    host, voices = voices_fixture()
    t = make_transcript("e1", ["Smooth"], ["Smooth"], primary_gender="masculine", secondary_gender="feminine")
    resolved = vs.pick(t, host=host, voices=voices, usage={})
    assert voices[resolved.primary.voice_name].gender_feel == "masculine"
    assert voices[resolved.secondary.voice_name].gender_feel == "masculine"


def test_rotation_penalizes_used_voices():
    host, voices = voices_fixture()
    t = make_transcript("e1", ["Soft", "Gentle", "Warm"], ["Easy-going"])
    fresh = vs.pick(t, host=host, voices=voices, usage={})
    primary_first = fresh.primary.voice_name
    # Heavily penalize the first pick: 100 prior uses
    biased_usage = {primary_first: 100}
    biased = vs.pick(t, host=host, voices=voices, usage=biased_usage)
    assert biased.primary.voice_name != primary_first


def test_apply_writes_voices_resolved(tmp_path):
    host, _ = voices_fixture()
    t = make_transcript("rotate-test-1", ["Soft", "Gentle"], ["Easy-going"])
    p = tmp_path / "rotate-test-1.json"
    ts.save(t, p)
    usage_path = tmp_path / "voice_usage.json"
    out = vs.apply(p, usage_path=usage_path)
    assert out.voices_resolved is not None
    # Persist
    again = ts.load(p)
    assert again.voices_resolved is not None
    assert again.voices_resolved.host.voice_name == host
    # Usage file written
    usage = vs.load_usage(usage_path)
    assert sum(usage.values()) == 1  # reader only


def test_apply_idempotent_without_force(tmp_path):
    t = make_transcript("idempotent-1", ["Soft"], ["Easy-going"])
    p = tmp_path / "idempotent-1.json"
    ts.save(t, p)
    usage_path = tmp_path / "voice_usage.json"
    vs.apply(p, usage_path=usage_path)
    usage_after_first = dict(vs.load_usage(usage_path))
    vs.apply(p, usage_path=usage_path)  # second call should be a no-op
    assert vs.load_usage(usage_path) == usage_after_first


def test_rotation_across_episodes(tmp_path):
    """Across many episodes with the same requirements, multiple voices should appear."""
    host, _ = voices_fixture()
    usage_path = tmp_path / "voice_usage.json"
    chosen_primary: list[str] = []
    for i in range(10):
        t = make_transcript(f"rot-{i}", ["Soft", "Gentle", "Warm", "Smooth"], ["Easy-going"])
        p = tmp_path / f"rot-{i}.json"
        ts.save(t, p)
        out = vs.apply(p, usage_path=usage_path)
        chosen_primary.append(out.voices_resolved.primary.voice_name)
    distinct = set(chosen_primary)
    assert len(distinct) >= 3, f"rotation only produced {len(distinct)} voices: {chosen_primary}"
