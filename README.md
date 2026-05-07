# erowid-podcast

A sleep-friendly narrated podcast pipeline. Generic content-agnostic core + Erowid adapter.

The core pipeline (transcript → voice-select → tts → mix → tag) consumes a generic
`transcript.json` schema and produces a tagged MP3 file. Source-specific work
(Erowid scrape/curate/translate) lives under `pipeline/adapters/erowid/`. Adding a
new source means writing a new adapter that produces valid `transcript.json`.

The current TTS contract is intentionally simple: one fixed show narrator voice
for intro/outro, plus one episode-specific reader voice for the report body.
Quoted dialogue stays in the reader's voice unless a source truly requires a
different treatment. Prompting follows Google's Gemini TTS guidance: use the
style prompt as the main control surface, keep transcript text semantically
aligned with that style, and avoid expressive inline markup tags like
`[whispering]` or `[curious]` in long-form narration.

See `/Users/alexbaldwin/.claude/plans/https-github-com-lfnovo-podcast-creator-lazy-alpaca.md`
for the full design.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Choose one auth path in .env.local:
# 1. GOOGLE_API_KEY for the Gemini Developer API
# 2. GOOGLE_GENAI_USE_VERTEXAI=true with either:
#    - a Google Cloud API key for Vertex AI, or
#    - GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION plus ADC
$EDITOR .env.local

# Fetch the music bed library:
python scripts/fetch_beds.py

# Run the demo (Erowid → 5 finished MP3s):
pipeline erowid scrape --limit 50
# → in Claude Code:
#   /curate-batch 30
#   /translate-batch 5
pipeline voice-select
pipeline tts
pipeline mix
pipeline tag
# → finished episodes in data/audio/episodes/
```

## Layout

- `pipeline/` — generic content-agnostic core (transcript schema, voice picker, TTS, mix, tag).
- `pipeline/adapters/erowid/` — Erowid-specific scraper, curator, translator.
- `config/voices.yaml` — all 30 Gemini TTS voices with their documented attributes.
- `config/style_defaults.yaml` — default Gemini TTS prompt scaffold for stable narration.
- `config/substances.yaml` — Erowid substance allowlist + index seeds.
- `.claude/commands/` — slash commands that orchestrate parallel subagents for LLM stages.

## Tech

- Python 3.11+
- Gemini 3.1 Flash TTS
- ffmpeg (bed shaping, loudnorm, MP3 encode)
- Claude Code subagents for the LLM editing/translation stages

## TTS Auth

The pipeline supports two Gemini TTS auth modes:

- `GOOGLE_API_KEY`: the Gemini Developer API / AI Studio path. This is the
  simplest setup, but preview TTS models can still hit AI Studio per-model
  daily quotas.
- `GOOGLE_GENAI_USE_VERTEXAI=true`: the billed Vertex AI / Cloud Text-to-Speech
  path. Use either a Google Cloud API key that is valid for Vertex AI, or
  `GOOGLE_CLOUD_PROJECT` plus `GOOGLE_CLOUD_LOCATION` with Application Default
  Credentials on the machine. AI Studio API keys do not work on Vertex AI.

You can also raise the client HTTP timeout with
`GEMINI_HTTP_TIMEOUT_SECONDS=180` if long TTS requests are slow to return.

## Music

Bed tracks come from [`netbymatt/ws4kp-music`](https://github.com/netbymatt/ws4kp-music)
(non-holiday root tracks). Attribution surfaces in every episode's ID3 comment.
