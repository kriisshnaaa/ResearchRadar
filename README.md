# ResearchRadar

ResearchRadar fetches live sources for a user-entered topic, ranks and
deduplicates the results, asks Gemini to write a briefing from that evidence,
and sends the briefing to Telegram. Source links are attached to the digest
from the fetched records.

## Sources

- **Research papers:** arXiv search, queried with the entered topic.
- **News:** GNews when configured, otherwise topic-specific Google News RSS.
  Set `NEWS_API_PROVIDER=disabled` only to turn news off.
- **Articles and engineering blogs:** RSS or Atom feeds listed in `RSS_FEEDS`
  (comma-separated). These feeds are optional; the news provider still returns
  topic-specific article links when no feeds are configured.

The Gemini API key and Telegram bot token/chat ID are required to generate and
deliver a digest. arXiv and Google News RSS do not require API keys. GNews is
optional. `REQUEST_TIMEOUT_SECONDS` bounds external request waits, including
Gemini generation.

## Run

From this directory:

1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY`,
   `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID`.
2. Optionally set `GNEWS_API_KEY` and RSS/Atom feed URLs in `RSS_FEEDS`.
3. Install dependencies with `python -m pip install -r requirements.txt`.
4. Start the CLI with `python main.py` and enter a topic.

Run tests with `python -m pytest -q`.
