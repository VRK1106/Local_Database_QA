"""Phase 7 guards: no cloud or embedding-only model is ever offered or picked; voice can be off."""

import pytest

from src import ollama_client


@pytest.mark.parametrize("model,ok", [
    ({"name": "qwen2.5:3b-instruct", "capabilities": ["completion"]}, True),
    ({"name": "qwen2.5-coder:latest"}, True),
    ({"name": "kimi-k3.1-pro:cloud", "remote_host": "https://ollama.com"}, False),
    ({"name": "gpt-oss:120b-cloud"}, False),
    ({"name": "nomic-embed-text:latest", "capabilities": ["embedding"]}, False),
    ({"name": ""}, False),
])
def test_only_local_text_models_are_offered(model, ok):
    assert ollama_client.is_local_generator(model) is ok


def test_model_list_drops_cloud_and_embedding_models(monkeypatch):
    class Resp:
        status_code = 200

        def json(self):
            return {"models": [{"name": "kimi-k3.1-pro:cloud", "remote_host": "https://ollama.com",
                                "capabilities": ["completion"]},
                               {"name": "nomic-embed-text:latest", "capabilities": ["embedding"]},
                               {"name": "qwen2.5:1.5b", "capabilities": ["completion"]}]}

    class Client:
        def get(self, *a, **k):
            return Resp()

    monkeypatch.setattr(ollama_client, "get_sync_client", lambda: Client())
    monkeypatch.setattr(ollama_client, "_models_cache", None)
    assert ollama_client.list_ollama_models() == ["qwen2.5:1.5b"]


def test_voice_can_be_switched_off(monkeypatch):
    from app import app
    from src.auth import create_user, get_user_by_username
    if not get_user_by_username("voice_off_user"):
        create_user(username="voice_off_user", password="Password@123", role="placement", must_change_password=False)
    client = app.test_client()
    client.post("/login", data={"username": "voice_off_user", "password": "Password@123"})
    monkeypatch.setenv("VOICE_ENABLED", "0")
    res = client.post("/api/transcribe", data={})
    assert res.status_code == 503
