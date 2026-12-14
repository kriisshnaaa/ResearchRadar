from types import SimpleNamespace

import pytest

from researchradar.delivery.telegram import (
    TelegramDelivery,
    TelegramDeliveryError,
    _sanitize_html,
    split_message,
    split_html_message,
)
from researchradar.models import Record
from researchradar.summarization.gemini_client import GeminiSummarizer, GeminiError


def record():
    return Record.create("RAG paper", "arxiv", "arXiv", "https://arxiv.org/abs/1",
                         "A useful abstract about retrieval augmented generation " * 2, "RAG")


def test_gemini_uses_only_evidence_and_rejects_bad_url():
    class Models:
        def generate_content(self, **kwargs):
            assert "https://arxiv.org/abs/1" in kwargs["contents"]
            assert "RESEARCH TOPIC" in kwargs["contents"]
            assert "WHAT'S HAPPENING" in kwargs["contents"]
            assert "2500 characters" in kwargs["contents"]
            return SimpleNamespace(text="Summary based on evidence. Sources: https://arxiv.org/abs/1")
    result = GeminiSummarizer("key", "model", client=SimpleNamespace(models=Models())).summarize("RAG", [record()])
    assert "Summary" in result.text

    class BadModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="Made up https://evil.example/a")
    with pytest.raises(GeminiError):
        GeminiSummarizer("key", "model", retries=0, client=SimpleNamespace(models=BadModels())).summarize("RAG", [record()])


def test_gemini_accepts_punctuation_on_evidence_url():
    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(
                text="A useful briefing. Sources: [arXiv](https://arxiv.org/abs/1)."
            )

    result = GeminiSummarizer(
        "key",
        "model",
        client=SimpleNamespace(models=Models()),
    ).summarize("RAG", [record()])
    assert "arXiv" in result.text


def test_gemini_accepts_html_entities_and_query_variants_on_evidence_url():
    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(
                text="Briefing. Source: https://arxiv.org/abs/1?utm_source=telegram&amp;x=1"
            )

    result = GeminiSummarizer(
        "key",
        "model",
        client=SimpleNamespace(models=Models()),
    ).summarize("RAG", [record()])
    assert "Briefing" in result.text


def test_gemini_attaches_source_link_when_model_omits_it():
    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="A useful summary based on the supplied research.")

    result = GeminiSummarizer(
        "key",
        "model",
        retries=0,
        client=SimpleNamespace(models=Models()),
    ).summarize("RAG", [record()])
    assert '<a href="https://arxiv.org/abs/1">' in result.text


def test_gemini_client_uses_configured_request_timeout(monkeypatch):
    from google import genai

    client_options = []

    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="A useful evidence-based research digest.")

    def create_client(**kwargs):
        client_options.append(kwargs)
        return SimpleNamespace(models=Models())

    monkeypatch.setattr(genai, "Client", create_client)
    GeminiSummarizer("key", "model", timeout_seconds=2.5).summarize("RAG", [record()])
    assert client_options[0]["http_options"].timeout == 2500
    assert client_options[0]["http_options"].retry_options.attempts == 1


def test_gemini_still_rejects_unsupported_source_links():
    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="Unsupported source https://evil.example/a")

    with pytest.raises(GeminiError, match="no valid digest"):
        GeminiSummarizer(
            "key",
            "model",
            retries=0,
            client=SimpleNamespace(models=Models()),
        ).summarize("RAG", [record()])


def test_gemini_empty_list_never_calls_client():
    with pytest.raises(GeminiError):
        GeminiSummarizer("key", "model", client=object()).summarize("RAG", [])


def test_telegram_splits_and_confirms_response():
    sent = []
    class Response:
        status_code = 200
        def json(self):
            return {"ok": True, "result": {"message_id": 1}}
    def post(url, **kwargs):
        assert "key" in url and kwargs["json"]["chat_id"] == "chat"
        assert kwargs["json"]["parse_mode"] == "HTML"
        sent.append(kwargs["json"]["text"])
        return Response()
    delivery = TelegramDelivery("key", "chat", max_chars=100, post=post)
    assert delivery.send("paragraph\n\n" + ("word " * 100)) > 1
    assert all(len(part) <= 100 for part in sent)


def test_telegram_sanitizes_html_without_removing_supported_formatting():
    text = '<b>News & updates</b> <a href="https://example.com?a=1&b=2">source</a>'
    sanitized = _sanitize_html(text)
    assert sanitized == '<b>News &amp; updates</b> <a href="https://example.com?a=1&b=2">source</a>'
    assert "<script>" not in _sanitize_html("<script>alert(1)</script>")


def test_telegram_html_split_keeps_tags_balanced():
    parts = split_html_message("<b>" + ("word " * 1000) + "</b>", max_chars=100)
    assert len(parts) > 1
    for part in parts:
        assert part.count("<b>") == part.count("</b>")
        assert len(part) <= 100


def test_telegram_html_split_keeps_links_balanced_and_preserves_href():
    href = "https://example.com/research"
    parts = split_html_message(
        f'<a href="{href}">' + ("long source title " * 20) + "</a>",
        max_chars=100,
    )
    assert len(parts) > 1
    for part in parts:
        assert part.count("<a ") == part.count("</a>") == 1
        assert f'<a href="{href}">' in part
        assert len(part) <= 100


def test_telegram_delivery_accepts_long_source_link_split_across_messages():
    sent = []

    class Response:
        status_code = 200
        def json(self):
            return {"ok": True}

    delivery = TelegramDelivery(
        "key",
        "chat",
        max_chars=100,
        post=lambda url, **kwargs: (sent.append(kwargs["json"]["text"]) or Response()),
    )
    count = delivery.send(
        '<b>Sources</b>\n<a href="https://example.com/research">'
        + ("a long source title " * 20)
        + "</a>"
    )
    assert count > 1
    assert all(part.count("<a ") == part.count("</a>") for part in sent)


def test_telegram_api_error():
    class Response:
        status_code = 400
        def json(self):
            return {"ok": False, "description": "bad request"}
    with pytest.raises(TelegramDeliveryError):
        TelegramDelivery("key", "chat", post=lambda *a, **k: Response()).send("hello")
