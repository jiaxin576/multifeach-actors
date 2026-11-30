#!/usr/bin/env python3
"""Unified local runner for both zero-key, zero-login Apify Actors.

Usage examples:
    python3 run_local.py polymarket --mode search --query "OpenAI" --limit 5
    python3 run_local.py polymarket --mode trending --sort-by volume24hr --limit 5
    python3 run_local.py polymarket --serve --port 4321

    python3 run_local.py wechat --query "AI Agent" --limit 5 --summary-only
    python3 run_local.py wechat --query "AI Agent" --limit 5
    python3 run_local.py wechat --serve --port 4322
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ACTOR_DIRS = {
    "polymarket": ROOT / "actors" / "polymarket-odds-tracker",
    "wechat": ROOT / "actors" / "wechat-official-account-scraper",
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ACTOR_DIRS:
        print(
            "Usage: python3 run_local.py <polymarket|wechat> [actor args...]\n\n"
            "Examples:\n"
            "  python3 run_local.py polymarket --mode search --query 'OpenAI' --limit 5\n"
            "  python3 run_local.py polymarket --mode trending --limit 5\n"
            "  python3 run_local.py polymarket --serve --port 4321\n"
            "  python3 run_local.py wechat --query 'AI Agent' --limit 5 --summary-only\n"
            "  python3 run_local.py wechat --serve --port 4322\n"
        )
        return 1

    actor_key = sys.argv[1]
    actor_dir = ACTOR_DIRS[actor_key]
    forward_args = sys.argv[2:]
    if not forward_args:
        forward_args = ["--help"]

    env = dict(os.environ)
    cmd = [sys.executable, "-m", "src", *forward_args]
    return subprocess.call(cmd, cwd=str(actor_dir), env=env)


if __name__ == "__main__":
    raise SystemExit(main())
