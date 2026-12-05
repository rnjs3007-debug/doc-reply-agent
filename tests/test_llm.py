import os


def test_tracing_off_without_langsmith_key(monkeypatch):
    from src.llm import setup_tracing
    monkeypatch.setenv("LANGSMITH_API_KEY", "")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert setup_tracing() is False and os.environ["LANGSMITH_TRACING"] == "false"
    monkeypatch.setenv("LANGSMITH_API_KEY", "dummy-key")
    assert setup_tracing() is True and os.environ["LANGSMITH_TRACING"] == "true"
