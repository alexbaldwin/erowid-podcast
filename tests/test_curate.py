"""Hard-filter and queue-ranking unit tests for the Erowid curate stage."""
import json

from pipeline.adapters.erowid.curate import hard_filter_one, _curation_priority


CFG = {
    "allow_substances": ["Cannabis", "MDMA", "Mushrooms"],
    "deny_substances": ["Salvia divinorum", "Datura", "DXM"],
    "deny_categories": ["Bad Trips"],
    "kill_words": ["hospital", "panic", "seizure"],
    "min_word_count": 1500,
    "max_word_count": 6000,
    "min_year": 2000,
    "min_rating": 0,   # rating is often 0 in Erowid; don't reject on it for tests
}


def row(**over):
    base = {
        "title": "A pleasant evening",
        "substances": json.dumps(["Cannabis"]),
        "year": 2015,
        "rating": 3,
        "word_count": 2500,
        "body_text": "I sat down and waited for the effects.",
    }
    base.update(over)
    return base


def test_passes_typical_calm_report():
    ok, reason = hard_filter_one(row(), CFG)
    assert ok, reason


def test_rejects_too_short():
    ok, reason = hard_filter_one(row(word_count=500), CFG)
    assert not ok
    assert "word_count" in reason


def test_rejects_too_long():
    ok, reason = hard_filter_one(row(word_count=10000), CFG)
    assert not ok


def test_rejects_old_year():
    ok, reason = hard_filter_one(row(year=1995), CFG)
    assert not ok
    assert "year" in reason


def test_rejects_deny_substance():
    ok, reason = hard_filter_one(row(substances=json.dumps(["Salvia divinorum"])), CFG)
    assert not ok
    assert "deny" in reason


def test_rejects_substance_not_in_allowlist():
    ok, reason = hard_filter_one(row(substances=json.dumps(["Heroin"])), CFG)
    assert not ok
    assert "allowlist" in reason


def test_rejects_combo_with_off_allowlist_substance():
    ok, reason = hard_filter_one(row(substances=json.dumps(["Cannabis", "DMT"])), CFG)
    assert not ok
    assert "allowlist" in reason


def test_rejects_bad_trips_category_in_title():
    ok, reason = hard_filter_one(row(title="A Bad Trips report from 2015"), CFG)
    assert not ok
    assert "deny_category" in reason


def test_rejects_high_kill_word_density():
    body = "panic panic seizure hospital panic seizure hospital panic"
    ok, reason = hard_filter_one(row(body_text=body), CFG)
    assert not ok
    assert "kill_word_density" in reason


def test_curation_priority_prefers_calm_single_substance_titles():
    calm = row(
        title="A beautiful evening of peace and insight",
        substances=json.dumps(["Cannabis"]),
        word_count=2200,
        year=2024,
    )
    chaotic = row(
        title="Panic, fear, and a frustrating binge",
        substances=json.dumps(["Cannabis", "Pharms - Alprazolam", "Alcohol"]),
        word_count=2200,
        year=2024,
    )
    assert _curation_priority(calm) > _curation_priority(chaotic)


def test_curation_priority_penalizes_sleep_unsafe_title_signals():
    calm = row(
        title="Serene reflections in nature",
        substances=json.dumps(["Mushrooms"]),
        word_count=2400,
        year=2024,
    )
    alarming = row(
        title="Ego Death and Terror in Purgatory",
        substances=json.dumps(["Mushrooms"]),
        word_count=2400,
        year=2024,
    )
    assert _curation_priority(calm) > _curation_priority(alarming)
