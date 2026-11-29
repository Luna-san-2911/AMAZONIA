"""Exercise real LangChain model adapters without network calls."""
import pytest

pytest.importorskip("langchain_openai")
from langchain_core.language_models.chat_models import BaseChatModel
from amazonia.providers import make_model


def test_cloud_ollama_uses_real_chat_model(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "not-real")
    model = make_model("ollama-cloud:gemma4:31b")
    assert isinstance(model, BaseChatModel)
    assert model.model_name == "gemma4:31b"
    assert str(model.openai_api_base).rstrip("/") == "https://ollama.com/v1"
    assert model.openai_api_key.get_secret_value() == "not-real"


def test_local_ollama_uses_real_chat_model_without_key(monkeypatch):
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    model = make_model("ollama-local:llama3.2")
    assert isinstance(model, BaseChatModel)
    assert model.model_name == "llama3.2"
    assert str(model.openai_api_base).rstrip("/") == "http://localhost:11434/v1"
