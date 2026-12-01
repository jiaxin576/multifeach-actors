#!/usr/bin/env python3
"""Convenience CLI launcher for the unified MultiFetch Intelligence Crawler.

Examples:
    # Run BOTH Polymarket + WeChat concurrently
    python3 run_local.py --query "OpenAI" --sources polymarket,wechat --limit 5 --wechat-summary-only

    # Run Polymarket trending only
    python3 run_local.py --sources polymarket --polymarket-mode trending --limit 5

    # Run WeChat Official Accounts only
    python3 run_local.py --sources wechat --query "AI Agent" --limit 5

    # Start unified Standby HTTP API server (serves /crawl, /polymarket/*, /wechat/*)
    python3 run_local.py --serve --port 4321
"""

from __future__ import annotations

import asyncio
import sys

from src.main import main

if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv.append("--help")
    asyncio.run(main())
