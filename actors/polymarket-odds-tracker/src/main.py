"""Apify Dual-Mode (Standard Actor + Server Standby) & Local CLI entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict

from .scraper import run_polymarket_task
from .server import serve_standby


async def run_apify_actor() -> None:
    """Run inside Apify platform (auto-switches between Standby Server and Batch Input run)."""
    from apify import Actor

    async with Actor:
        meta_origin = getattr(Actor.configuration, "meta_origin", None) or os.environ.get(
            "APIFY_META_ORIGIN", ""
        )
        if str(meta_origin).upper() == "STANDBY":
            port = int(
                getattr(Actor.configuration, "web_server_port", 0)
                or os.environ.get("ACTOR_WEB_SERVER_PORT", "4321")
            )
            Actor.log.info(f"Starting Polymarket Standby Server on port {port}...")
            await asyncio.to_thread(serve_standby, "0.0.0.0", port)
            return

        actor_input: Dict[str, Any] = await Actor.get_input() or {}
        Actor.log.info(f"Running Polymarket Odds Tracker with input: {json.dumps(actor_input, ensure_ascii=False)}")

        result = await asyncio.to_thread(run_polymarket_task, actor_input)
        items = result.get("items") or []

        if items:
            await Actor.push_data(items)

        await Actor.set_value(
            "OUTPUT_SUMMARY",
            {
                "mode": result["mode"],
                "query": result["query"],
                "total": result["total"],
                "webhook": result["webhook"],
            },
        )
        Actor.log.info(f"Completed Polymarket run: pushed {len(items)} event(s) to default dataset.")


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Polymarket Live Odds & Volume Tracker (zero API key, zero login)."
    )
    parser.add_argument("--mode", choices=["search", "trending", "event"], default="search")
    parser.add_argument("--query", "-q", default="", help="Search keywords (mode=search)")
    parser.add_argument("--event-slug", default="", help="Polymarket event slug or URL (mode=event)")
    parser.add_argument("--limit", "-n", type=int, default=20, help="Max results (1-100)")
    parser.add_argument(
        "--sort-by",
        choices=["volume24hr", "volume", "liquidity", "createdAt"],
        default="volume24hr",
        help="Trending sort metric",
    )
    parser.add_argument("--include-closed", action="store_true", help="Include closed/resolved markets")
    parser.add_argument("--min-volume", type=float, default=0.0, help="Min total USD volume filter")
    parser.add_argument("--since", default="", help="Only keep events updated since YYYY-MM-DD")
    parser.add_argument("--must-include", default="", help="Comma-separated required title keywords")
    parser.add_argument("--webhook-url", default="", help="Optional webhook URL to push results")
    parser.add_argument("--output", "-o", default="", help="Write JSON results to file path")
    parser.add_argument("--serve", action="store_true", help="Run local Standby HTTP API server")
    parser.add_argument("--port", type=int, default=4321, help="HTTP port when using --serve")
    return parser


async def main() -> None:
    is_apify_env = bool(os.environ.get("APIFY_IS_AT_HOME") or os.environ.get("APIFY_TOKEN"))
    if is_apify_env and len(sys.argv) == 1:
        await run_apify_actor()
        return

    # If invoked with no CLI args and apify SDK is installed inside Apify container/CLI
    if len(sys.argv) == 1:
        try:
            import apify  # noqa: F401

            await run_apify_actor()
            return
        except ImportError:
            pass

    args = build_cli_parser().parse_args()
    if args.serve:
        serve_standby("0.0.0.0", args.port)
        return

    actor_input = {
        "mode": args.mode,
        "query": args.query,
        "eventSlug": args.event_slug,
        "maxResults": args.limit,
        "sortBy": args.sort_by,
        "activeOnly": not args.include_closed,
        "minVolume": args.min_volume,
        "sinceDate": args.since,
        "mustIncludeKeywords": [s.strip() for s in args.must_include.split(",") if s.strip()],
        "webhookUrl": args.webhook_url,
    }
    result = run_polymarket_task(actor_input)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"[polymarket] Saved {result['total']} event(s) -> {out_path}")
    else:
        print(text)
