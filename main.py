"""ResearchRadar command-line entry point."""
from __future__ import annotations

import sys

from researchradar.config import Settings
from researchradar.logging_config import configure_logging
from researchradar.pipeline.runner import PipelineRunner


def main() -> int:
    print("ResearchRadar\n-------------")
    try:
        settings = Settings.from_env()
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}")
        return 2
    topic = input("Enter a research topic: ").strip()
    if not topic:
        print("Please enter a non-empty research topic.")
        return 2
    configure_logging(settings.log_level)
    print("Starting research pipeline...")
    runner = PipelineRunner(settings)
    result = runner.run(topic)
    for status in result.statuses:
        if not status.success:
            print(f"Source warning ({status.source_name}): {status.error}")
        else:
            print(f"{status.source_name}: {status.item_count} items")
    if result.error and result.digest is None:
        print(f"Research run failed: {result.error}")
        return 1
    if result.delivery_status == "sent":
        print(f"Research digest sent successfully ({len(result.items)} items).")
        return 0
    print(f"Delivery failed: {result.error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
