from pipeline import tts


def test_client_uses_api_key_auth(monkeypatch):
    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setattr(tts.genai, "Client", fake_client)

    tts._client()

    assert captured["api_key"] == "test-key"
    assert captured["http_options"].timeout == 180


def test_client_uses_vertexai_api_key_auth(monkeypatch):
    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_API_KEY", "cloud-key")
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.setattr(tts.genai, "Client", fake_client)

    tts._client()

    assert captured["vertexai"] is True
    assert captured["api_key"] == "cloud-key"
    assert "project" not in captured
    assert "location" not in captured


def test_client_uses_vertexai_adc_auth(monkeypatch):
    fake_creds = object()

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/service-account.json")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setenv("GEMINI_HTTP_TIMEOUT_SECONDS", "240")
    monkeypatch.setattr(tts.google.auth, "default", lambda scopes: (fake_creds, "demo-project"))

    client = tts._client()

    assert isinstance(client, tts._CloudTtsRestClient)
    assert client.project == "demo-project"
    assert client.credentials is fake_creds
    assert client.timeout_seconds == 240


def test_client_prefers_vertex_adc_over_api_key(monkeypatch):
    fake_creds = object()

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_API_KEY", "developer-key")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/service-account.json")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setattr(tts.google.auth, "default", lambda scopes: (fake_creds, "demo-project"))

    client = tts._client()

    assert isinstance(client, tts._CloudTtsRestClient)
    assert client.project == "demo-project"
    assert client.credentials is fake_creds
