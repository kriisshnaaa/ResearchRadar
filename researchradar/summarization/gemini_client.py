"""Official google-genai SDK adapter with bounded retry and output validation."""
from __future__ import annotations

import logging
import html
import re
import time
from typing import Any
from urllib.parse import urldefrag, urlsplit, urlunsplit

from ..models import Digest, Record
from .prompts import build_prompt

logger = logging.getLogger(__name__)


class GeminiError(RuntimeError):
    pass


class GeminiSummarizer:
    def __init__(self, api_key: str | None, model: str, max_input_chars: int = 30000,
                 retries: int = 2, client: Any = None, timeout_seconds: float = 20):
        self.api_key, self.model, self.max_input_chars, self.retries = api_key, model, max_input_chars, retries
        self.client = client
        self.timeout_seconds = timeout_seconds

    def summarize(self, topic: str, records: list[Record]) -> Digest:
        if not records:
            raise GeminiError("cannot summarize an empty item list")
        if not self.api_key and self.client is None:
            raise GeminiError("GEMINI_API_KEY is not configured")
        if self.client is None:
            try:
                from google import genai
                from google.genai import types
                self.client = genai.Client(
                    api_key=self.api_key,
                    http_options=types.HttpOptions(
                        timeout=max(1, round(self.timeout_seconds * 1000)),
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
            except Exception as exc:
                raise GeminiError("could not initialize google-genai client") from exc
        prompts = [build_prompt(topic, records, self.max_input_chars), build_prompt(
            topic, records, self.max_input_chars, simple=True)]
        last_error: Exception | None = None
        for index, prompt in enumerate(prompts):
            try:
                logger.info("Requesting digest from Gemini (attempt %d/2)", index + 1)
                response = self.client.models.generate_content(model=self.model, contents=prompt)
                text = _response_text(response)
                _validate_output(text, records)
                return Digest(text=_attach_source_links(text, records))
            except Exception as exc:
                last_error = exc
                if index == 0:
                    logger.warning(
                        "Gemini request failed or returned invalid output (%s); retrying with a simpler prompt",
                        type(exc).__name__,
                    )
                    time.sleep(0.5)
                    continue
        detail = str(last_error) or type(last_error).__name__
        raise GeminiError(f"Gemini returned no valid digest: {detail}") from last_error


def _response_text(response: Any) -> str:
    if isinstance(response, str):
        return response.strip()
    text = getattr(response, "text", None)
    if text:
        return str(text).strip()
    if isinstance(response, dict):
        return str(response.get("text") or response.get("output_text") or "").strip()
    return ""


def _validate_output(text: str, records: list[Record]) -> None:
    if not text or len(text) < 20:
        raise ValueError("empty or malformed Gemini output")
    allowed = {
        _canonical_url(record.url)
        for record in records
    } | {
        _canonical_url(url)
        for record in records
        for url in record.related_urls
    }
    urls = {
        _clean_generated_url(url)
        for url in re.findall(r"https?://[^\s<>{}\"']+", text)
    }
    if any(_canonical_url(url) not in allowed for url in urls):
        raise ValueError("Gemini output contains a URL not present in evidence")


def _attach_source_links(text: str, records: list[Record]) -> str:
    present = {
        _canonical_url(url)
        for url in re.findall(r"https?://[^\s<>{}\"']+", text)
    }
    links: list[str] = []
    seen: set[str] = set()
    for record in records:
        for url in [record.url, *record.related_urls]:
            canonical = _canonical_url(url)
            if canonical in seen:
                continue
            seen.add(canonical)
            if canonical in present:
                continue
            label = html.escape(f"{record.source_name}: {record.title}", quote=True)
            href = html.escape(url, quote=True)
            links.append(f'<a href="{href}">{label}</a>')
    if not links:
        return text
    return text.rstrip() + "\n\n🔗 <b>SOURCES</b>\n" + "\n".join(links)


def _clean_generated_url(url: str) -> str:
    return html.unescape(url).rstrip(".,;:!?)]}`>*_")


def _canonical_url(url: str) -> str:
    clean = _clean_generated_url(url.strip())
    clean, _ = urldefrag(clean)
    parts = urlsplit(clean)
    return urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        parts.path.rstrip("/"),
        "",
        "",
    ))
