"""Apify Dual-Mode (Standard Actor + Standby Server) & Local CLI entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict

from .orchestrator import run_unified_crawl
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
            Actor.log.info(f"Starting MultiFetch Intelligence Standby Server on port {port}...")
            await asyncio.to_thread(serve_standby, "0.0.0.0", port)
            return

        actor_input: Dict[str, Any] = await Actor.get_input() or {}
        Actor.log.info(
            f"Running MultiFetch Intelligence Crawler with input: {json.dumps(actor_input, ensure_ascii=False)}"
        )

        # Resolve optional Apify Proxy URL when running on Apify Cloud
        if not actor_input.get("proxyUrl") and actor_input.get("proxyConfiguration"):
            try:
                proxy_cfg = await Actor.create_proxy_configuration(
                    actor_proxy_input=actor_input.get("proxyConfiguration")
                )
                if proxy_cfg:
                    proxy_url = await proxy_cfg.new_url()
                    if proxy_url:
                        actor_input["proxyUrl"] = proxy_url
            except Exception as exc:
                Actor.log.warning(f"Proxy configuration skipped: {exc}")

        result = await asyncio.to_thread(run_unified_crawl, actor_input)
        items = result.get("items") or []

        if items:
            await Actor.push_data(items)

        await Actor.set_value(
            "OUTPUT_SUMMARY",
            {
                "query": result["query"],
                "sources": result["sources"],
                "total": result["total"],
                "countsBySource": result["countsBySource"],
                "errors": result["errors"],
                "webhook": result["webhook"],
            },
        )
        Actor.log.info(
            f"Completed MultiFetch run: pushed {len(items)} item(s) "
            f"(counts={result['countsBySource']}, errors={result['errors']})."
        )


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MultiFetch Intelligence Crawler: concurrently run Polymarket + WeChat Official Account scrapers."
    )
    parser.add_argument(
        "--sources",
        "-s",
        default="polymarket,wechat",
        help="Comma-separated sources to run: polymarket, wechat, or all (default: polymarket,wechat)",
    )
    parser.add_argument("--query", "-q", default="", help="Shared search query for all selected sources")
    parser.add_argument("--polymarket-query", default="", help="Optional query override for Polymarket")
    parser.add_argument("--wechat-query", default="", help="Optional query override for WeChat")
    parser.add_argument("--limit", "-n", type=int, default=10, help="Max results per source (1-50)")
    parser.add_argument("--since", default="", help="Optional ISO date lower bound (YYYY-MM-DD)")

    # Polymarket options
    parser.add_argument(
        "--polymarket-mode",
        choices=["search", "trending", "event"],
        default="search",
        help="Polymarket mode (default: search)",
    )
    parser.add_argument("--polymarket-slug", default="", help="Polymarket event slug/URL (mode=event)")
    parser.add_argument(
        "--polymarket-sort",
        choices=["volume24hr", "volume", "liquidity", "createdAt"],
        default="volume24hr",
        help="Polymarket trending sort metric",
    )
    parser.add_argument("--polymarket-include-closed", action="store_true", help="Include closed markets")
    parser.add_argument("--polymarket-min-volume", type=float, default=0.0, help="Min total USD volume")

    # WeChat options
    parser.add_argument(
        "--wechat-mode",
        choices=["search", "account", "article"],
        default="search",
        help="WeChat mode (default: search)",
    )
    parser.add_argument("--wechat-account", default="", help="Filter by WeChat Official Account name")
    parser.add_argument("--wechat-url", action="append", default=[], help="Direct mp.weixin.qq.com URL (repeatable)")
    parser.add_argument("--wechat-summary-only", action="store_true", help="Skip WeChat full body fetch (fast mode)")
    parser.add_argument("--wechat-no-solver", action="store_true", help="Disable Playwright captcha solver")
    parser.add_argument("--wechat-strict-full-text", action="store_true", help="Drop WeChat items if full text fails")
    parser.add_argument("--wechat-max-chars", type=int, default=5000, help="Max chars per WeChat article")

    # Automation & server options
    parser.add_argument("--webhook-url", default="", help="Optional webhook URL to push combined results")
    parser.add_argument("--proxy-url", default="", help="Optional HTTP/HTTPS proxy URL")
    parser.add_argument("--output", "-o", default="", help="Save combined JSON output to file")
    parser.add_argument("--serve", action="store_true", help="Run local unified Standby HTTP API server")
    parser.add_argument("--port", type=int, default=4321, help="HTTP port when using --serve (default: 4321)")
    return parser


async def main() -> None:
    is_apify_env = bool(os.environ.get("APIFY_IS_AT_HOME") or os.environ.get("APIFY_TOKEN"))
    if is_apify_env and len(sys.argv) == 1:
        await run_apify_actor()
        return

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

    actor_input: Dict[str, Any] = {
        "sources": args.sources,
        "query": args.query,
        "polymarketQuery": args.polymarket_query,
        "wechatQuery": args.wechat_query,
        "maxResultsPerSource": args.limit,
        "sinceDate": args.since,
        "polymarketMode": args.polymarket_mode,
        "polymarketEventSlug": args.polymarket_slug,
        "polymarketSortBy": args.polymarket_sort,
        "polymarketActiveOnly": not args.polymarket_include_closed,
        "polymarketMinVolume": args.polymarket_min_volume,
        "wechatMode": "article" if args.wechat_url else args.wechat_mode,
        "wechatAccountFilter": args.wechat_account,
        "wechatArticleUrls": args.wechat_url,
        "wechatFetchFullContent": not args.wechat_summary_only,
        "wechatEnableCaptchaSolver": not args.wechat_no_solver,
        "wechatAllowSummaryFallback": not args.wechat_strict_full_text,
        "wechatMaxContentChars": args.wechat_max_chars,
        "webhookUrl": args.webhook_url,
        "proxyUrl": args.proxy_url,
    }

    result = run_unified_crawl(actor_input)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(
            f"[multifetch] Saved {result['total']} item(s) "
            f"(counts={result['countsBySource']}) -> {out_path}"
        )
    else:
        print(text)
