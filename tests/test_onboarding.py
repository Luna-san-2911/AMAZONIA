import io
from amazonia.forest import green, banner
from amazonia.onboarding import load_home, config_path
from amazonia.storage import write_json

def test_model_precedence(tmp_path, monkeypatch):
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    write_json(config_path(tmp_path), {"model": "openai:test"})
    assert load_home(tmp_path) == "openai:test"
    monkeypatch.setenv("AMAZONIA_MODEL", "anthropic:test")
    assert load_home(tmp_path) == "anthropic:test"
    assert load_home(tmp_path, "openai:override") == "openai:override"

def test_plain_output():
    assert green("hello", io.StringIO()) == "hello"
    assert "A M A Z O N I A" in banner()
