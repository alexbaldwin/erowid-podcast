"""Erowid translate-stage helpers — verifies LLM output written by /translate-batch."""
from __future__ import annotations

from pathlib import Path

from ... import paths, transcript as ts
from . import curate


def verify_outputs(top_n: int = 5) -> tuple[list[Path], list[str]]:
    """For each item in the translate worklist, check that the transcript file
    exists and round-trips through validation. Returns (good_paths, missing_or_bad_ids).
    """
    import json as _json
    worklist_path = paths.WORKLIST_DIR / "translate.json"
    if not worklist_path.exists():
        raise FileNotFoundError(
            "translate worklist missing; run `pipeline erowid translate-worklist` first"
        )
    items = _json.loads(worklist_path.read_text())["items"]
    good: list[Path] = []
    bad: list[str] = []
    written_ids: list[str] = []
    for item in items[:top_n]:
        target = paths.ROOT / item["transcript_target"]
        if not target.exists():
            bad.append(item["report_id"])
            continue
        try:
            t = ts.load(target)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{item['report_id']} (validation failed: {e})")
            continue
        if t.unsuitable:
            bad.append(f"{item['report_id']} (marked unsuitable: {t.unsuitable_reason})")
            continue
        good.append(target)
        written_ids.append(item["report_id"])
    if written_ids:
        curate.mark_translated(written_ids)
    return good, bad


__all__ = ["verify_outputs"]
