---
description: Classify the curation worklist via parallel Task subagents (Erowid stage E2).
argument-hint: "[limit]"
---

You are orchestrating Erowid report classification for sleep-friendliness.

# Steps

1. Read the worklist at `data/worklist/curate.json`. It contains a list of items, each with a `report_id`, `metadata`, and `body_text`.
   - If the file is missing, instruct the user to run `pipeline erowid curate-worklist` first and stop.
   - Optional positional argument `$1` caps the number of items processed (default: all).

2. Read the prompt template at `config/prompts/classify.md`. This is the system prompt for each subagent.

3. Fan out **parallel Task subagents** — one per worklist item — using `subagent_type: general-purpose`. In a single message, send up to 8 Task calls in parallel; if the worklist has more than 8 items, send subsequent batches of 8 after each one finishes.

   Each subagent's prompt should be:
   ```
   <classify.md content here>

   ---

   Report ID: <report_id>
   Metadata: <metadata json>

   <body_text>
   ```

   Tell the subagent: "Reply with ONLY the single-line JSON object specified in the prompt above. No prose, no code fences."

4. As each subagent returns, parse its single-line JSON output. Append a line to `data/worklist/curate.results.jsonl` in this exact shape:
   ```json
   {"report_id": "<id>", "calmness": <int>, "safe_for_sleep": <bool>, "note": "<...>"}
   ```

   If a subagent returns malformed output, log it but skip that report.

5. After all batches complete, run:
   ```bash
   pipeline erowid curate-ingest
   ```
   to write the results back to SQLite.

6. Print a brief summary: `N classified, M safe_for_sleep=true, distribution of calmness scores`.

# Notes

- Don't read or write to anything except `data/worklist/curate.results.jsonl` and the worklist file.
- Subagents do NOT have side effects — they only return text. You collect their text and write the results file yourself.
- If `$1` (limit) is given, only process the first $1 items from the worklist.
