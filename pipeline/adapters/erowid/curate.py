"""Erowid hard-filter curation + worklist generation for the LLM stages.

Two LLM stages live in Claude Code as slash commands:
- /curate-batch  reads worklist from `data/worklist/curate.json`,
                  classifies each report, writes results back to SQLite via
                  `pipeline erowid curate-ingest`.
- /translate-batch reads worklist from `data/worklist/translate.json`,
                    produces transcript.json files in `data/transcripts/`.

This module owns:
- hard_filter(): apply allowlist/denylist + word count + rating
- build_curate_worklist(): emit the work for /curate-batch
- ingest_classifier_results(): write LLM scores back to SQLite
- build_translate_worklist(): pick top-N safe reports for /translate-batch
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import yaml

from ... import paths
from . import db

POSITIVE_TITLE_HINTS = (
    "amazing", "appreciation", "beautiful", "bliss", "calm", "connections",
    "enchanted", "enjoyable", "euphoria", "glory", "golden", "gratitude",
    "healing", "insight", "joy", "lightness", "nature", "peace",
    "relax", "serene", "spiritual", "sun", "transformative", "wonderful",
)
NEGATIVE_TITLE_HINTS = (
    "anxiety", "binge", "break up", "dark", "death", "demon", "ego death",
    "fascism", "fear", "fiasco", "frustrating", "hell", "hollow core",
    "incoherent", "insanity", "interruption", "jail", "nightmare", "orgasm",
    "pain", "painful", "panic", "puke", "purgatory", "psychosis", "regret",
    "side effects", "terror", "warning", "withdrawal", "wrong",
)


def _load_substances_config(path: Path = paths.SUBSTANCES_YAML) -> dict:
    return yaml.safe_load(path.read_text())


def _has_any(haystack: str, needles: list[str]) -> bool:
    h = haystack.lower()
    return any(n.lower() in h for n in needles)


def _all_substances_allowed(substances: list[str], allow_substances: list[str]) -> bool:
    if not allow_substances:
        return True
    lowered_allow = [s.lower() for s in allow_substances]
    return bool(substances) and all(
        any(allowed in (substance or "").lower() for allowed in lowered_allow)
        for substance in substances
    )


def _kill_word_density(text: str, kill_words: list[str]) -> float:
    if not text:
        return 0.0
    words = max(1, len(text.split()))
    hits = sum(1 for kw in kill_words if re.search(rf"\b{re.escape(kw)}\b", text, re.I))
    return hits / max(1, len(kill_words))   # fraction of kill-words present, 0..1


def _curation_priority(row: dict) -> int:
    """Heuristic rank for which hard-pass survivors to classify first.

    The strict classifier remains the source of truth. This just surfaces likely
    calm, single-reader candidates earlier than obviously chaotic combos.
    """
    title = (row.get("title") or "").lower()
    try:
        substances = json.loads(row.get("substances") or "[]")
    except json.JSONDecodeError:
        substances = []

    score = 0

    # Fewer moving parts tends to correlate with more coherent sleep listening.
    if len(substances) == 1:
        score += 10
    elif len(substances) > 1:
        score -= 3 * (len(substances) - 1)

    positive_matches = sum(1 for hint in POSITIVE_TITLE_HINTS if hint in title)
    negative_matches = sum(1 for hint in NEGATIVE_TITLE_HINTS if hint in title)
    score += 3 * positive_matches
    score -= 4 * negative_matches

    joined = " ".join(substances).lower()
    if "high cbd" in joined:
        score += 3
    if "high thc" in joined:
        score -= 2
    if any(bad in joined for bad in ("pharms", "pharmaceutical", "alcohol", "amphetamine")):
        score -= 4

    word_count = row.get("word_count") or 0
    if 1600 <= word_count <= 4200:
        score += 2

    year = row.get("year") or 0
    score += min(max(year - 2000, 0), 20) // 5
    return score


def hard_filter_one(row: dict, cfg: dict) -> tuple[bool, Optional[str]]:
    """Return (passes, reason_if_not). Reason is None on pass."""
    if row.get("word_count") is None or row["word_count"] < cfg["min_word_count"]:
        return False, f"word_count<{cfg['min_word_count']}"
    if row["word_count"] > cfg["max_word_count"]:
        return False, f"word_count>{cfg['max_word_count']}"
    year = row.get("year") or 0
    if year and year < cfg["min_year"]:
        return False, f"year<{cfg['min_year']}"
    rating = row.get("rating") or 0
    if rating and rating < cfg["min_rating"]:
        return False, f"rating<{cfg['min_rating']}"
    title = (row.get("title") or "").lower()
    if any(c.lower() in title for c in cfg.get("deny_categories", [])):
        return False, "deny_category"
    substances = json.loads(row.get("substances") or "[]")
    sub_str = " ".join(substances)
    if cfg["deny_substances"] and _has_any(sub_str, cfg["deny_substances"]):
        return False, "deny_substance"
    if not _all_substances_allowed(substances, cfg.get("allow_substances", [])):
        return False, "not_in_allowlist"
    body = row.get("body_text") or ""
    if cfg["kill_words"]:
        density = _kill_word_density(body, cfg["kill_words"])
        if density > 0.4:    # >40% of kill-words present → likely distressing
            return False, f"kill_word_density={density:.2f}"
    return True, None


def hard_filter_all() -> tuple[int, int]:
    """Run hard filters across all unfiltered reports. Returns (passed, rejected)."""
    cfg = _load_substances_config()
    passed = rejected = 0
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM reports").fetchall()
        for row in rows:
            ok, reason = hard_filter_one(dict(row), cfg)
            conn.execute(
                "UPDATE reports SET hard_filter_pass = ?, hard_filter_reason = ? WHERE id = ?",
                (1 if ok else 0, reason, row["id"]),
            )
            if ok:
                passed += 1
            else:
                rejected += 1
    return passed, rejected


def build_curate_worklist(limit: int = 30, dest: Path = None) -> Path:
    """Emit a worklist of hard-filter survivors needing LLM classification."""
    dest = dest or (paths.WORKLIST_DIR / "curate.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, substances, dose_text, year, gender, age, word_count, body_text "
            "FROM reports WHERE hard_filter_pass = 1 AND calmness IS NULL "
            "ORDER BY year DESC",
        ).fetchall()
    ranked = sorted(
        (dict(r) for r in rows),
        key=lambda r: (-_curation_priority(r), -(r.get("year") or 0), -(r.get("word_count") or 0), r["id"]),
    )[:limit]
    items = []
    for r in ranked:
        items.append({
            "report_id": r["id"],
            "metadata": {
                "title": r["title"],
                "substances": json.loads(r["substances"] or "[]"),
                "dose": r["dose_text"],
                "year": r["year"],
                "gender": r["gender"],
                "age": r["age"],
            },
            "body_text": r["body_text"],
            "result_target": "data/worklist/curate.results.jsonl",
        })
    dest.write_text(json.dumps({"items": items}, indent=2))
    return dest


def ingest_classifier_results(results_path: Path = None) -> int:
    """Read JSONL results from /curate-batch and write to SQLite."""
    results_path = results_path or (paths.WORKLIST_DIR / "curate.results.jsonl")
    if not results_path.exists():
        raise FileNotFoundError(f"no classifier results at {results_path}")
    n = 0
    with db.connect() as conn, open(results_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            conn.execute(
                "UPDATE reports SET calmness = ?, safe_for_sleep = ?, classifier_note = ? WHERE id = ?",
                (obj.get("calmness"), 1 if obj.get("safe_for_sleep") else 0,
                 obj.get("note", ""), obj["report_id"]),
            )
            n += 1
    return n


def build_translate_worklist(top_n: int = 5, min_calmness: int = 7, dest: Path = None) -> Path:
    dest = dest or (paths.WORKLIST_DIR / "translate.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, substances, dose_text, year, gender, age, body_text, "
            "       calmness, classifier_note "
            "FROM reports "
            "WHERE hard_filter_pass = 1 AND safe_for_sleep = 1 AND calmness >= ? "
            "  AND transcript_written = 0 "
            "ORDER BY calmness DESC, rating DESC LIMIT ?",
            (min_calmness, top_n),
        ).fetchall()
    items = []
    for r in rows:
        items.append({
            "report_id": r["id"],
            "metadata": {
                "title": r["title"],
                "substances": json.loads(r["substances"] or "[]"),
                "dose": r["dose_text"],
                "year": r["year"],
                "gender": r["gender"],
                "age": r["age"],
            },
            "calmness": r["calmness"],
            "classifier_note": r["classifier_note"],
            "body_text": r["body_text"],
            "transcript_target": f"data/transcripts/erowid-{r['id']}.json",
        })
    dest.write_text(json.dumps({"items": items}, indent=2))
    return dest


def mark_translated(report_ids: list[str]) -> None:
    with db.connect() as conn:
        conn.executemany(
            "UPDATE reports SET transcript_written = 1 WHERE id = ?",
            [(rid,) for rid in report_ids],
        )


__all__ = [
    "hard_filter_one",
    "hard_filter_all",
    "build_curate_worklist",
    "ingest_classifier_results",
    "build_translate_worklist",
    "mark_translated",
]
