"""Telegram Bot API delivery using HTTPS POST and conservative message chunks."""
from __future__ import annotations

import time
import html
import re
from typing import Any

import requests


class TelegramDeliveryError(RuntimeError):
    pass


def split_message(text: str, max_chars: int = 3500) -> list[str]:
    if not text:
        return []
    if max_chars < 100:
        raise ValueError("max_chars is too small")
    parts: list[str] = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        cut = _safe_cut(remaining, max_chars)
        parts.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        parts.append(remaining)
    return parts


def split_html_message(text: str, max_chars: int = 3500) -> list[str]:
    """Split Telegram HTML without leaving tags open across message parts."""
    if not text:
        return []
    if max_chars < 100:
        raise ValueError("max_chars is too small")

    tokens = re.split(r"(<\/?[a-zA-Z][^>]*>)", text)
    parts: list[str] = []
    current: list[str] = []
    open_tags: list[tuple[str, str]] = []

    def closing() -> str:
        return "".join(f"</{tag}>" for tag, _ in reversed(open_tags))

    def opening() -> str:
        return "".join(markup for _, markup in open_tags)

    def flush() -> None:
        if current:
            parts.append("".join(current) + closing())
            current.clear()
            current.extend([opening()])

    for token in tokens:
        if not token:
            continue
        if token.startswith("<"):
            tag_match = re.match(r"</?\s*([a-zA-Z]+)", token)
            tag = tag_match.group(1).lower() if tag_match else ""
            if token.startswith("</"):
                match_index = next(
                    (index for index in range(len(open_tags) - 1, -1, -1)
                     if open_tags[index][0] == tag),
                    None,
                )
                if match_index is not None:
                    while len(open_tags) - 1 > match_index:
                        nested_tag, _ = open_tags.pop()
                        current.append(f"</{nested_tag}>")
                    open_tags.pop()
                    current.append(token)
                else:
                    current.append(html.escape(token, quote=False))
            elif tag in _ALLOWED_TAGS:
                open_tags.append((tag, token))
                current.append(token)
            else:
                current.append(token)
            continue

        while token:
            available = max_chars - len("".join(current)) - len(closing())
            if available <= 0:
                if "".join(current) == opening():
                    raise ValueError("HTML tags leave no room for message content")
                flush()
                available = max_chars - len("".join(current)) - len(closing())
            if len(token) <= available:
                current.append(token)
                break
            cut = max(token.rfind("\n", 0, available), token.rfind(" ", 0, available))
            if cut <= 0:
                cut = available
            current.append(token[:cut].rstrip())
            flush()
            token = token[cut:].lstrip()

    if current and "".join(current).strip():
        parts.append("".join(current) + closing())
    return [part for part in parts if part.strip()]


def _safe_cut(text: str, limit: int) -> int:
    candidates = [text.rfind("\n\n", 0, limit), text.rfind("\n", 0, limit), text.rfind(" ", 0, limit)]
    cut = max(candidates)
    if cut <= 0:
        cut = limit
    # Never split inside a URL where a paragraph has no convenient boundary.
    last_open = text.rfind("http", 0, cut)
    last_close = max(text.rfind(" ", 0, cut), text.rfind("\n", 0, cut))
    if last_open > last_close:
        # Leave the complete URL for the next part rather than cutting it or
        # exceeding Telegram's configured bound.
        if last_close > 0:
            cut = last_close
    return cut


class TelegramDelivery:
    def __init__(self, token: str | None, chat_id: str | None, timeout: float = 20,
                 max_chars: int = 3500, retries: int = 2, post: Any = None):
        self.token, self.chat_id, self.timeout = token, chat_id, timeout
        self.max_chars, self.retries, self.post = max_chars, retries, post or requests.post
        self.sent_parts = 0

    def send(self, text: str) -> int:
        if not self.token or not self.chat_id:
            raise TelegramDeliveryError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
        parts = split_html_message(_sanitize_html(text), self.max_chars)
        if not parts:
            raise TelegramDeliveryError("cannot send an empty digest")
        for part in parts:
            self._send_part(part)
            self.sent_parts += 1
        return self.sent_parts

    def _send_part(self, part: str) -> None:
        endpoint = f"https://api.telegram.org/bot{self.token}/sendMessage"
        for attempt in range(self.retries + 1):
            try:
                response = self.post(
                    endpoint,
                    json={
                        "chat_id": self.chat_id,
                        "text": part,
                        "parse_mode": "HTML",
                    },
                                     timeout=self.timeout)
                payload = response.json()
                if response.status_code == 429 and attempt < self.retries:
                    time.sleep(_retry_after(payload))
                    continue
                if response.status_code >= 500 and attempt < self.retries:
                    time.sleep(min(2 ** attempt, 4))
                    continue
                if response.status_code >= 400 or not isinstance(payload, dict) or payload.get("ok") is not True:
                    description = payload.get("description", "Telegram API error") if isinstance(payload, dict) else "invalid response"
                    raise TelegramDeliveryError(f"Telegram delivery failed (status {response.status_code}): {description}")
                return
            except requests.Timeout as exc:
                if attempt >= self.retries:
                    raise TelegramDeliveryError("Telegram request timed out") from exc
                time.sleep(min(2 ** attempt, 4))
            except ValueError as exc:
                raise TelegramDeliveryError("Telegram returned invalid JSON") from exc


def _retry_after(payload: Any) -> float:
    try:
        return min(float(payload["parameters"]["retry_after"]), 10)
    except (KeyError, TypeError, ValueError):
        return 1.0


_ALLOWED_TAGS = {"b", "i", "u", "s", "code", "pre", "a"}
_TAG_PATTERN = re.compile(r"(<\/?[a-zA-Z][^>]*>)")


def _sanitize_html(text: str) -> str:
    """Escape dynamic text while preserving Telegram's supported safe tags."""
    chunks: list[str] = []
    position = 0
    for match in _TAG_PATTERN.finditer(text):
        chunks.append(html.escape(text[position:match.start()], quote=False))
        tag = match.group(1)
        tag_name_match = re.match(r"</?\s*([a-zA-Z]+)", tag)
        tag_name = tag_name_match.group(1).lower() if tag_name_match else ""
        if tag_name in _ALLOWED_TAGS and _valid_tag(tag, tag_name):
            chunks.append(tag)
        else:
            chunks.append(html.escape(tag, quote=False))
        position = match.end()
    chunks.append(html.escape(text[position:], quote=False))
    return "".join(chunks)


def _valid_tag(tag: str, tag_name: str) -> bool:
    if tag_name != "a":
        return tag in {f"<{tag_name}>", f"</{tag_name}>"}
    return bool(re.fullmatch(r'<a\s+href="https?://[^"]+">', tag, re.IGNORECASE)) or tag == "</a>"
