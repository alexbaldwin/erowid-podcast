---
description: Translate curated Erowid reports into transcript.json files via parallel subagents (Erowid stage E3).
argument-hint: "[limit]"
---

You are orchestrating the translation of curated Erowid reports into the generic `transcript.json` format consumed by the audio pipeline.

# Steps

1. Read the worklist at `data/worklist/translate.json`. It contains items with `report_id`, `metadata`, `calmness`, `classifier_note`, `body_text`, and `transcript_target`.
   - If missing, tell the user to run `pipeline erowid translate-worklist` first and stop.
   - Optional positional argument `$1` caps the number of items processed (default: all in worklist).

2. Read the prompt template at `config/prompts/translate.md`. Read the style defaults at `config/style_defaults.yaml` so you can fill in the `style` block.

3. Fan out **parallel Task subagents** — one per worklist item — using `subagent_type: general-purpose`. Up to 4 in parallel (translate is heavier per call than classify).

   Each subagent's prompt should be:
   ```
   <translate.md content here>

   ---

   Default style block (from config/style_defaults.yaml):
   <yaml-as-json or formatted block of the audio_profile / scene / directors_notes / sample_context>

   Report metadata: <metadata json>
   Calmness score: <calmness>
   Classifier note: "<classifier_note>"

   Report body:
   <body_text>
   ```

   Tell each subagent: "Reply with ONLY the single JSON object that conforms to the Transcript schema described above. No prose, no code fences. The JSON must validate."

4. As each subagent returns, write its JSON output to the path in `transcript_target`. Don't post-process — the subagent's output should already be valid.

5. After all subagents return, run:
   ```bash
   pipeline erowid translate-verify --top-n <count>
   ```
   This validates each transcript file via the pydantic schema and marks them as written in SQLite.

6. Print summary: which transcripts validated, which failed (with the validation error), and which were marked `unsuitable` and dropped.

# Notes

- The pipeline is content-agnostic from this point onward: once each `transcript.json` validates, voice-select / TTS / mix / tag operate without any Erowid-specific knowledge.
- Subagents return text only; YOU write the transcript files to disk.
- If a subagent's output isn't valid JSON, retry once with the message "Your previous response was not valid JSON. Reply with ONLY the JSON object, nothing else." If it fails again, log and skip that report.
