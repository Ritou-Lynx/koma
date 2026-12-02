#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Standalone CLI runner to fetch fresh authentic English articles into Echo (.data/articles/).

Can be run manually or scheduled via Windows Task Scheduler:
    .\\backend\\.venv\\Scripts\\python.exe backend\\scripts\\fetch_daily_english.py --count 2
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.media.article_curator import curate_fresh_english_articles  # noqa: E402


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Fetch fresh authentic English articles into Echo.")
    parser.add_argument("--count", type=int, default=1, help="Number of articles to curate (1-5)")
    args = parser.parse_args()

    records = await curate_fresh_english_articles(count=args.count, mark_daily_auto=True)
    print(
        json.dumps(
            {
                "ok": len(records) > 0,
                "fetched": len(records),
                "titles": [r.title for r in records],
            },
            ensure_ascii=False,
        )
    )
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
