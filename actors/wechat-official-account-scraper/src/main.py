"""Apify Dual-Mode (Standard Actor + Server Standby) & Local CLI entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict

from .scraper import run_wechat_task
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
            Actor.log.info(f"Starting WeChat Official Account Standby Server on port {port}...")
            await asyncio.to_thread(serve_standby, "0.0.0.0", port)
            return

        actor_input: Dict[str, Any] = await Actor.get_input() or {}
        Actor.log.info(
            f"Running WeChat Official Account Scraper with input: {json.dumps(actor_input, ensure_ascii=False)}"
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

        result = await asyncio.to_thread(run_wechat_task, actor_input)
        items = result.get("items") or []

        if items:
            await Actor.push_data(items)

        await Actor.set_value(
            "OUTPUT_SUMMARY",
            {
                "mode": result["mode"],
                "query": result["query"],
                "accountFilter": result["accountFilter"],
                "total": result["total"],
                "webhook": result["webhook"],
            },
        )
        Actor.log.info(f"Completed WeChat run: pushed {len(items)} article(s) to default dataset.")


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="WeChat Official Account Article Search & Full-Text Scraper (zero key, zero login)."
    )
    parser.add_argument("--mode", choices=["search", "account", "article"], default="search")
    parser.add_argument("--query", "-q", default="", help="Search keyword")
    parser.add_argument("--account", default="", help="Filter by Official Account name")
    parser.add_argument("--url", action="append", default=[], help="Direct mp.weixin.qq.com article URL (repeatable)")
    parser.add_argument("--limit", "-n", type=int, default=10, help="Max articles (1-50)")
    parser.add_argument("--since", default="", help="Published since date YYYY-MM-DD")
    parser.add_argument("--summary-only", action="store_true", help="Skip full body fetch (fast metadata/summary mode)")
    parser.add_argument("--no-solver", action="store_true", help="Disable Playwright captcha auto-solver")
    parser.add_argument("--strict-full-text", action="store_true", help="Drop items if full text cannot be fetched")
    parser.add_argument("--max-chars", type=int, default=5000, help="Max characters per article body")
    parser.add_argument("--webhook-url", default="", help="Optional webhook URL to push results")
    parser.add_argument("--output", "-o", default="", help="Write JSON results to file path")
    parser.add_argument("--serve", action="store_true", help="Run local Standby HTTP API server")
    parser.add_argument("--port", type=int, default=4322, help="HTTP port when using --serve")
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

    actor_input = {
        "mode": "article" if args.url else args.mode,
        "query": args.query,
        "accountFilter": args.account,
        "articleUrls": args.url,
        "maxResults": args.limit,
        "sinceDate": args.since,
        "fetchFullContent": not args.summary_only,
        "enableCaptchaSolver": not args.no_solver,
        "allowSummaryFallback": not args.strict_full_text,
        "maxContentChars": args.max_chars,
        "webhookUrl": args.webhook_url,
    }
    result = run_wechat_task(actor_input)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"[wechat] Saved {result['total']} article(s) -> {out_path}")
    else:
        print(text)
