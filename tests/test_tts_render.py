from types import SimpleNamespace

import pytest

from pipeline import transcript as ts
from pipeline import tts
from pipeline.tts import plan_chunks, render_chunk


def make_t(segments: list[tuple[str, str]]):
    return ts.Transcript(
        episode_id="t1",
        title="t",
        source=ts.Source(adapter="t", url="https://x"),
        role_requirements=ts.RoleRequirements(
            primary=ts.RoleRequirement(),
            secondary=ts.RoleRequirement(),
        ),
        voices_resolved=ts.VoicesResolved(
            host=ts.ResolvedVoice(voice_name="Vindemiatrix", role_label="Narrator"),
            primary=ts.ResolvedVoice(voice_name="Achernar", role_label="Reader"),
            secondary=ts.ResolvedVoice(voice_name="Achernar", role_label="Reader"),
        ),
        style=ts.Style(
            audio_profile="Warm, steady, close-mic narration.",
            scene="A quiet late-night reading.",
            directors_notes="Natural pacing. No theatrics.",
            sample_context="A reflective long-form story.",
        ),
        segments=[ts.Segment(role=r, text=t) for r, t in segments],
    )


def _audio_response(data: bytes):
    return SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            inline_data=SimpleNamespace(
                                data=data,
                                mime_type="audio/pcm",
                            )
                        )
                    ]
                )
            )
        ]
    )


class _FakeModels:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls: list[str] = []
        self.models_used: list[str] = []

    def generate_content(self, *, model, contents, config):  # noqa: ARG002
        self.models_used.append(model)
        self.calls.append(contents)
        outcome = self._outcomes[len(self.calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _FakeClient:
    def __init__(self, outcomes):
        self.models = _FakeModels(outcomes)


def test_render_chunk_falls_back_to_compact_prompt_after_internal_error():
    transcript = make_t([("primary", "A quiet story about sitting on a porch.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError("500 INTERNAL. {'error': {'code': 500, 'status': 'INTERNAL'}}"),
        _audio_response(b"pcm"),
    ])

    pcm = render_chunk(client, transcript, chunk)

    assert pcm == b"pcm"
    assert len(client.models.calls) == 2
    assert "# AUDIO PROFILE" in client.models.calls[0]
    assert "# AUDIO PROFILE" not in client.models.calls[1]
    assert "Read the transcript exactly as written." in client.models.calls[1]


def test_render_chunk_keeps_retrying_same_prompt_for_quota_errors(monkeypatch):
    transcript = make_t([("host", "Tonight's report is a quiet reflection.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError("429 RESOURCE_EXHAUSTED"),
        RuntimeError("429 RESOURCE_EXHAUSTED"),
        RuntimeError("429 RESOURCE_EXHAUSTED"),
        RuntimeError("429 RESOURCE_EXHAUSTED"),
    ])
    monkeypatch.setattr("pipeline.tts.time.sleep", lambda *_args, **_kwargs: None)

    with pytest.raises(RuntimeError, match="429 RESOURCE_EXHAUSTED"):
        render_chunk(client, transcript, chunk)

    assert len(client.models.calls) == 4
    assert all("# AUDIO PROFILE" in call for call in client.models.calls)


def test_render_chunk_surfaces_clear_vertex_api_key_error():
    transcript = make_t([("host", "Tonight's report is a quiet reflection.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError("401 UNAUTHENTICATED. API keys are not supported by this API."),
    ])
    client.vertexai = True

    with pytest.raises(RuntimeError, match="AI Studio API keys are not supported in Vertex AI"):
        render_chunk(client, transcript, chunk)


def test_render_chunk_surfaces_clear_daily_quota_error():
    transcript = make_t([("host", "Tonight's report is a quiet reflection.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError(
            "429 RESOURCE_EXHAUSTED. quotaMetric generativelanguage.googleapis.com/"
            "generate_requests_per_model_per_day model gemini-3.1-flash-tts"
        ),
    ])

    with pytest.raises(RuntimeError, match="daily quota for gemini-3.1-flash-tts is exhausted"):
        render_chunk(client, transcript, chunk)


def test_render_chunk_tries_fallback_model_after_primary_failures(monkeypatch):
    transcript = make_t([("primary", "A quiet story about sitting on a porch.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError("503 backend unavailable"),
        RuntimeError("503 backend unavailable"),
        RuntimeError("503 backend unavailable"),
        RuntimeError("503 backend unavailable"),
        _audio_response(b"pcm"),
    ])
    monkeypatch.setenv("GEMINI_TTS_FALLBACK_MODELS", "gemini-2.5-pro-tts")
    monkeypatch.setattr("pipeline.tts.time.sleep", lambda *_args, **_kwargs: None)

    pcm, used_model = tts.render_chunk_with_model(client, transcript, chunk)

    assert pcm == b"pcm"
    assert used_model == "gemini-2.5-pro-tts"
    assert client.models.models_used == [
        "gemini-3.1-flash-tts-preview",
        "gemini-3.1-flash-tts-preview",
        "gemini-3.1-flash-tts-preview",
        "gemini-3.1-flash-tts-preview",
        "gemini-2.5-pro-tts",
    ]


def test_render_chunk_surfaces_clear_vertex_permission_error():
    transcript = make_t([("host", "Tonight's report is a quiet reflection.")])
    chunk = plan_chunks(transcript)[0]
    client = _FakeClient([
        RuntimeError(
            "403 PERMISSION_DENIED. Permission 'aiplatform.endpoints.predict' denied "
            "on resource '//aiplatform.googleapis.com/projects/demo/locations/global/"
            "publishers/google/models/gemini-3.1-flash-tts-preview'"
        ),
    ])
    client.vertexai = True

    with pytest.raises(RuntimeError, match="Grant the service account or caller the Vertex AI User role"):
        render_chunk(client, transcript, chunk)


def test_render_chunk_cloud_tts_falls_back_to_compact_prompt(monkeypatch):
    transcript = make_t([("primary", "A quiet story about sitting on a porch.")])
    chunk = plan_chunks(transcript)[0]
    client = tts._CloudTtsRestClient(
        project="demo-project",
        credentials=object(),
        timeout_seconds=180,
    )
    prompts: list[str] = []

    def fake_cloud_request(client, *, prompt, text, voice_name, model):  # noqa: ARG001
        prompts.append(prompt)
        if len(prompts) == 1:
            raise RuntimeError(
                'HTTP 500: {"error":{"code":500,"message":"Unable to generate audio. Please try again.","status":"INTERNAL"}}'
            )
        return b"pcm"

    monkeypatch.setattr("pipeline.tts._cloud_tts_request", fake_cloud_request)

    pcm = render_chunk(client, transcript, chunk)

    assert pcm == b"pcm"
    assert len(prompts) == 2
    assert "# AUDIO PROFILE" not in prompts[0]
    assert "Read the transcript exactly as written." in prompts[0]
    assert "Read the transcript naturally and exactly as written." in prompts[1]


def test_render_chunk_cloud_tts_falls_back_after_unspecified_safety_code(monkeypatch):
    transcript = make_t([("host", "That was report number sixty-four thousand.")])
    chunk = plan_chunks(transcript)[0]
    client = tts._CloudTtsRestClient(
        project="demo-project",
        credentials=object(),
        timeout_seconds=180,
    )
    prompts: list[str] = []

    def fake_cloud_request(client, *, prompt, text, voice_name, model):  # noqa: ARG001
        prompts.append(prompt)
        if len(prompts) == 1:
            raise RuntimeError(
                'HTTP 400: {"error":{"code":400,"message":"Cloud Text-to-Speech could not generate audio because the input text or prompt violates Vertex AI\\u0027s usage guidelines. Support codes: 54702341","status":"INVALID_ARGUMENT"}}'
            )
        return b"pcm"

    monkeypatch.setattr("pipeline.tts._cloud_tts_request", fake_cloud_request)

    pcm = render_chunk(client, transcript, chunk)

    assert pcm == b"pcm"
    assert len(prompts) == 2
