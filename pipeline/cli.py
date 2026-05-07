"""CLI entrypoint — `pipeline <command>`. Loads .env.local automatically."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import typer
from dotenv import load_dotenv

from . import paths


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _has_api_key() -> bool:
    return bool(os.environ.get("GOOGLE_API_KEY")) and os.environ["GOOGLE_API_KEY"] != "your-key-here"


def _has_adc_hint() -> bool:
    return bool(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"))


def _vertex_requested() -> bool:
    return _env_truthy("GOOGLE_GENAI_USE_VERTEXAI")


def _has_vertex_adc_config() -> bool:
    return (
        _vertex_requested()
        and bool(os.environ.get("GOOGLE_CLOUD_PROJECT"))
        and bool(os.environ.get("GOOGLE_CLOUD_LOCATION"))
    )


def _tts_auth_mode() -> str:
    if _vertex_requested():
        if _has_adc_hint() and _has_vertex_adc_config():
            return "vertex-adc"
        if _has_api_key():
            return "vertex-api-key"
        return "vertex-misconfigured"
    if _has_api_key():
        return "api-key"
    return "none"


def _load_env() -> None:
    local = paths.ROOT / ".env.local"
    if local.exists():
        load_dotenv(local)
    example = paths.ROOT / ".env.example"
    if example.exists() and not _has_api_key() and not _vertex_requested():
        load_dotenv(example)


_load_env()
paths.ensure_dirs()

app = typer.Typer(help="Sleep-narration podcast pipeline. See README.md.", no_args_is_help=True)
erowid_app = typer.Typer(help="Erowid adapter commands.", no_args_is_help=True)
app.add_typer(erowid_app, name="erowid")


# ----- Erowid adapter commands -----

@erowid_app.command("scrape")
def erowid_scrape(
    limit: int = typer.Option(50, help="Max reports to fetch."),
    ids: str = typer.Option("", help="Comma-separated report IDs to fetch (overrides discover)."),
):
    """Scrape Erowid reports into data/raw/ + SQLite."""
    from .adapters.erowid import scrape

    if ids:
        report_ids = [s.strip() for s in ids.split(",") if s.strip()]
    else:
        seeds = scrape.load_seed_urls()
        if not seeds:
            typer.echo(
                "No seed URLs in config/substances.yaml. Provide --ids or fill in seed_urls "
                "(Erowid substance category index URLs)."
            )
            raise typer.Exit(code=1)
        typer.echo(f"Discovering up to {limit} report IDs from {len(seeds)} seed URLs...")
        report_ids = asyncio.run(scrape.discover_ids(seeds, limit))
        typer.echo(f"Found {len(report_ids)} IDs.")

    if not report_ids:
        typer.echo("No reports to scrape.")
        raise typer.Exit(code=1)

    typer.echo(f"Scraping {len(report_ids)} reports (rate-limited)...")
    saved = asyncio.run(scrape.scrape(report_ids))
    typer.echo(f"\n✓ {saved} reports saved to data/erowid.sqlite")


@erowid_app.command("hard-filter")
def erowid_hard_filter():
    """Apply allowlist/denylist filters to all scraped reports."""
    from .adapters.erowid import curate
    passed, rejected = curate.hard_filter_all()
    typer.echo(f"Hard filter: {passed} pass, {rejected} reject")


@erowid_app.command("curate-worklist")
def erowid_curate_worklist(limit: int = typer.Option(30)):
    """Build the worklist consumed by /curate-batch."""
    from .adapters.erowid import curate
    path = curate.build_curate_worklist(limit=limit)
    typer.echo(f"Curate worklist → {path.relative_to(paths.ROOT)}")


@erowid_app.command("curate-ingest")
def erowid_curate_ingest():
    """Read JSONL classifier results from /curate-batch and write to SQLite."""
    from .adapters.erowid import curate
    n = curate.ingest_classifier_results()
    typer.echo(f"Ingested {n} classifier results.")


@erowid_app.command("translate-worklist")
def erowid_translate_worklist(top_n: int = typer.Option(5), min_calmness: int = typer.Option(7)):
    """Build the worklist consumed by /translate-batch."""
    from .adapters.erowid import curate
    path = curate.build_translate_worklist(top_n=top_n, min_calmness=min_calmness)
    typer.echo(f"Translate worklist → {path.relative_to(paths.ROOT)}")


@erowid_app.command("translate-verify")
def erowid_translate_verify(top_n: int = typer.Option(5)):
    """Verify transcript.json files written by /translate-batch."""
    from .adapters.erowid import translate
    good, bad = translate.verify_outputs(top_n=top_n)
    for p in good:
        typer.echo(f"  ✓ {p.relative_to(paths.ROOT)}")
    for b in bad:
        typer.echo(f"  ✗ {b}")
    typer.echo(f"\n{len(good)} ok, {len(bad)} missing/invalid")


# ----- Generic core commands -----

@app.command("voice-select")
def cmd_voice_select(
    transcript: str = typer.Option("", help="Specific transcript file; default = all in data/transcripts/"),
    force: bool = typer.Option(False, help="Re-pick even if voices_resolved is set."),
):
    """Resolve the fixed narrator voice + episode-specific reader voice."""
    from . import voice_select
    if transcript:
        t = voice_select.apply(Path(transcript), force=force)
        typer.echo(
            f"  ✓ {t.episode_id}: narrator={t.voices_resolved.host.voice_name} "
            f"reader={t.voices_resolved.primary.voice_name}"
        )
    else:
        ts_list = voice_select.apply_all(force=force)
        for t in ts_list:
            typer.echo(
                f"  ✓ {t.episode_id}: narrator={t.voices_resolved.host.voice_name} "
                f"reader={t.voices_resolved.primary.voice_name}"
            )
        typer.echo(f"\nResolved voices for {len(ts_list)} transcripts.")


@app.command("tts")
def cmd_tts(
    transcript: str = typer.Option("", help="Specific transcript file; default = all."),
    limit: int = typer.Option(0, help="Cap on transcripts processed (0 = no cap)."),
    model: str = typer.Option(
        "",
        help="Override Gemini TTS model (e.g., gemini-2.5-flash-preview-tts). "
             "Default: GEMINI_TTS_MODEL env var or gemini-3.1-flash-tts-preview.",
    ),
):
    """Render TTS for transcripts via Gemini's narrator + reader flow."""
    from . import tts as tts_mod
    chosen = model or os.environ.get("GEMINI_TTS_MODEL", tts_mod.MODEL_DEFAULT)
    typer.echo(f"  using model: {chosen}")
    files = [Path(transcript)] if transcript else sorted(paths.TRANSCRIPTS_DIR.glob("*.json"))
    if limit:
        files = files[:limit]
    for f in files:
        typer.echo(f"  → TTS: {f.name}")
        wavs = tts_mod.render(f, model=chosen)
        typer.echo(f"    {len(wavs)} chunks rendered")


@app.command("mix")
def cmd_mix(
    transcript: str = typer.Option(""),
    limit: int = typer.Option(0),
):
    """Mix narration + bed → final MP3 episode."""
    from . import mix as mix_mod
    files = [Path(transcript)] if transcript else sorted(paths.TRANSCRIPTS_DIR.glob("*.json"))
    if limit:
        files = files[:limit]
    for f in files:
        typer.echo(f"  → MIX: {f.name}")
        ep = mix_mod.mix(f)
        typer.echo(f"    {ep.relative_to(paths.ROOT)}")


@app.command("tag")
def cmd_tag(
    transcript: str = typer.Option(""),
    limit: int = typer.Option(0),
):
    """Write ID3 metadata onto finished episode MP3s."""
    from . import tag as tag_mod
    from . import mix as mix_mod
    files = [Path(transcript)] if transcript else sorted(paths.TRANSCRIPTS_DIR.glob("*.json"))
    if limit:
        files = files[:limit]
    for f in files:
        from . import transcript as ts_mod
        t = ts_mod.load(f)
        mp3 = paths.EPISODES_DIR / f"{t.episode_id}.mp3"
        if not mp3.exists():
            typer.echo(f"  - skip {t.episode_id}: no MP3 (run mix first)")
            continue
        bed = mix_mod.pick_bed(t.episode_id) if t.music.bed_track == "auto" else None
        ep = tag_mod.tag(f, bed_track_name=(bed.name if bed else t.music.bed_track))
        typer.echo(f"  ✓ {ep.relative_to(paths.ROOT)}")


@app.command("info")
def cmd_info():
    """Print pipeline state summary."""
    n_raw = len(list(paths.RAW_DIR.glob("*.html"))) if paths.RAW_DIR.exists() else 0
    n_transcripts = len(list(paths.TRANSCRIPTS_DIR.glob("*.json"))) if paths.TRANSCRIPTS_DIR.exists() else 0
    n_episodes = len(list(paths.EPISODES_DIR.glob("*.mp3"))) if paths.EPISODES_DIR.exists() else 0
    n_beds = len(list(paths.BEDS_DIR.glob("*.mp3"))) if paths.BEDS_DIR.exists() else 0
    typer.echo(f"raw HTML:     {n_raw}")
    typer.echo(f"transcripts:  {n_transcripts}")
    typer.echo(f"episodes:     {n_episodes}")
    typer.echo(f"music beds:   {n_beds}")
    typer.echo(f"tts auth:     {_tts_auth_mode()}")
    typer.echo(f"GOOGLE_API_KEY set: {'yes' if _has_api_key() else 'no'}")
    typer.echo(f"GOOGLE_APPLICATION_CREDENTIALS set: {'yes' if _has_adc_hint() else 'no'}")
    typer.echo(f"VERTEX requested: {'yes' if _vertex_requested() else 'no'}")
    typer.echo(f"VERTEX ADC cfg: {'yes' if _has_vertex_adc_config() else 'no'}")


if __name__ == "__main__":
    app()
