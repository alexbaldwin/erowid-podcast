# erowid-podcast

A sleep-friendly narrated podcast pipeline. Generic content-agnostic core + Erowid adapter.

The core pipeline (transcript → voice-select → tts → mix → tag) consumes a generic
`transcript.json` schema and produces a tagged MP3 file. Source-specific work
(Erowid scrape/curate/translate) lives under `pipeline/adapters/erowid/`. Adding a
new source means writing a new adapter that produces valid `transcript.json`.

The TTS contract is intentionally simple: one fixed show narrator voice for
intro/outro, plus one episode-specific reader voice for the report body. Quoted
dialogue stays in the reader's voice unless a source truly requires a different
treatment. Prompting follows Google's Gemini TTS guidance: use the style prompt
as the main control surface, keep transcript text semantically aligned with that
style, and avoid expressive inline markup tags like `[whispering]` or
`[curious]` in long-form narration.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Configure auth — see "TTS Auth" below for both supported paths.
cp .env.example .env.local
$EDITOR .env.local

# Fetch the music bed library:
python scripts/fetch_beds.py

# Erowid adapter: scrape → hard filter → curate → translate.
pipeline erowid scrape --limit 50
pipeline erowid hard-filter
pipeline erowid curate-worklist --limit 30
#   in Claude Code:  /curate-batch 30
pipeline erowid curate-ingest
pipeline erowid translate-worklist --top-n 5 --min-calmness 7
#   in Claude Code:  /translate-batch 5
pipeline erowid translate-verify --top-n 5

# Generic core: voice → TTS → mix → tag.
pipeline voice-select
pipeline tts
pipeline mix
pipeline tag
# → finished episodes in data/audio/episodes/

# State summary at any stage:
pipeline info
```

The two `/curate-batch` and `/translate-batch` steps are Claude Code slash
commands defined in `.claude/commands/`. They fan out work across parallel
Task subagents for the LLM editing stages and write results back to disk for
the next pipeline step to pick up.

## Layout

- `pipeline/` — generic content-agnostic core (transcript schema, voice picker, TTS, mix, tag).
- `pipeline/adapters/erowid/` — Erowid-specific scraper, hard filter, curator, translator.
- `config/voices.yaml` — Gemini TTS voices with their documented attributes.
- `config/style_defaults.yaml` — default Gemini TTS prompt scaffold for stable narration.
- `config/substances.yaml` — Erowid substance allowlist, dose ceilings, and seed index URLs.
- `config/prompts/` — system prompts for the classify and translate LLM stages.
- `.claude/commands/` — slash commands that orchestrate parallel subagents for LLM stages.
- `scripts/fetch_beds.py` — downloads the music-bed library into `data/audio/beds/`.
- `data/` — local-only working directory: raw HTML, SQLite, transcripts, audio, voice usage. Gitignored.
- `tests/` — pytest suite (49 tests).

## Tech

- Python 3.11+
- Gemini 3.1 Flash TTS (Developer API or Vertex AI)
- ffmpeg (bed shaping, loudnorm, MP3 encode)
- Claude Code subagents for the LLM editing/translation stages

## TTS Auth

The pipeline supports two Gemini TTS auth modes. `pipeline info` prints the
detected mode (`api-key`, `vertex-api-key`, `vertex-adc`, `vertex-misconfigured`,
or `none`) so you can confirm what the CLI sees.

- **Gemini Developer API / AI Studio** — set `GOOGLE_API_KEY`. Simplest setup,
  but preview TTS models can hit AI Studio per-model daily quotas.
- **Vertex AI / Cloud Text-to-Speech** — set `GOOGLE_GENAI_USE_VERTEXAI=true`,
  then either:
  - a Google Cloud API key that is valid for Vertex AI in `GOOGLE_API_KEY`, or
  - `GOOGLE_CLOUD_PROJECT` + `GOOGLE_CLOUD_LOCATION` with Application Default
    Credentials on the machine (`GOOGLE_APPLICATION_CREDENTIALS` pointing at a
    service-account JSON, or `gcloud auth application-default login`).

  AI Studio API keys do **not** work on Vertex AI.

### TTS env knobs

| Variable | Default | Effect |
| --- | --- | --- |
| `GEMINI_TTS_MODEL` | `gemini-3.1-flash-tts-preview` | Override the TTS model. Also overridable per-run with `pipeline tts --model ...`. |
| `GEMINI_HTTP_TIMEOUT_SECONDS` | `180` | Raises the SDK HTTP timeout when long TTS requests are slow. |
| `GEMINI_TTS_CHUNK_CHAR_TARGET` | `1800` | Lower this for batches that hit the 500 INTERNAL / no-audio path; the renderer also falls back to progressively smaller prompts automatically. |

Each rendered episode writes a `models_used.json` manifest under its segments
directory recording the model and prompt-template version used.

## Reliability

- **Retries**: 4 attempts with exponential backoff (2s / 4s / 8s / 16s).
- **Prompt fallback**: when Gemini returns the observed 500 INTERNAL or
  no-audio path on a chunk, the renderer retries the same chunk with
  progressively smaller prompts before giving up.
- **Resume**: TTS, mix, and tag stages skip work that's already produced output
  on disk, so partial runs resume cleanly.

## Security

`.env.local` and any `*-service-account.json` (including the `sound-country-*`,
`gcp-key*`, and `*.gcp.json` patterns) are gitignored. Never commit a Google
Cloud service-account key — they contain private keys.

## Music

Bed tracks come from [`netbymatt/ws4kp-music`](https://github.com/netbymatt/ws4kp-music)
(non-holiday root tracks). Attribution surfaces in every episode's ID3 comment.

## Tests

```bash
pytest
```

49 tests covering transcript schema, voice selection, TTS chunking / client
auth / render path, Erowid scraper pagination, curate filters, mix, and tag.
