"""Unified concurrent orchestrator combining Polymarket & WeChat Official Account crawlers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

from .polymarket import run_polymarket_task
from .wechat import run_wechat_task

ALL_SOURCES = ("polymarket", "wechat")


def parse_sources(raw_sources: Any) -> List[str]:
    """Normalize `sources` parameter into an ordered deduplicated list of valid source keys."""
    if raw_sources is None or raw_sources == "":
        return list(ALL_SOURCES)
    if isinstance(raw_sources, str):
        parts = [s.strip().lower() for s in raw_sources.split(",") if s.strip()]
    elif isinstance(raw_sources, (list, tuple, set)):
        parts = [str(s).strip().lower() for s in raw_sources if str(s).strip()]
    else:
        parts = []

    if not parts or "all" in parts or "both" in parts:
        return list(ALL_SOURCES)

    valid: List[str] = []
    for p in parts:
        if p in ALL_SOURCES and p not in valid:
            valid.append(p)
    return valid or list(ALL_SOURCES)


def normalize_polymarket_record(item: Dict[str, Any]) -> Dict[str, Any]:
    """Wrap a Polymarket event into the unified multi-source dataset record schema."""
    leading_outcome = item.get("leadingOutcome") or ""
    leading_prob = float(item.get("leadingProbability") or 0.0)
    vol_total = float(item.get("volumeTotal") or 0.0)
    metric_parts = []
    if leading_outcome:
        metric_parts.append(f"{leading_outcome}: {leading_prob:.1f}%")
    if vol_total > 0:
        metric_parts.append(f"Vol: ${vol_total:,.0f}")

    return {
        "source": "polymarket",
        "id": str(item.get("eventId") or item.get("slug") or ""),
        "title": str(item.get("title") or ""),
        "url": str(item.get("url") or ""),
        "authorOrCategory": str(item.get("category") or "Polymarket"),
        "publishedDate": str(item.get("updatedAt") or item.get("endDate") or ""),
        "keyMetric": " | ".join(metric_parts) or "Polymarket Event",
        "content": str(item.get("summaryText") or item.get("question") or item.get("title") or ""),
        "fetchedAt": str(item.get("fetchedAt") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "details": item,
    }


def normalize_wechat_record(item: Dict[str, Any]) -> Dict[str, Any]:
    """Wrap a WeChat Official Account article into the unified multi-source dataset record schema."""
    content_source = str(item.get("contentSource") or "search_summary")
    content_len = int(item.get("contentLength") or len(str(item.get("content") or "")))
    return {
        "source": "wechat",
        "id": str(item.get("articleId") or ""),
        "title": str(item.get("title") or ""),
        "url": str(item.get("url") or ""),
        "authorOrCategory": str(item.get("accountName") or "WeChat"),
        "publishedDate": str(item.get("publishDate") or ""),
        "keyMetric": f"{content_source} ({content_len:,} chars)",
        "content": str(item.get("content") or item.get("summary") or ""),
        "fetchedAt": str(item.get("fetchedAt") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "details": item,
    }


def send_unified_webhook(
    webhook_url: str,
    summary_payload: Dict[str, Any],
    *,
    timeout: int = 10,
) -> Dict[str, Any]:
    """Push combined multi-source crawl results to Slack / Discord / Feishu / DingTalk / n8n."""
    if not webhook_url or not webhook_url.startswith(("http://", "https://")):
        return {"sent": False, "reason": "no_webhook_url"}

    items = summary_payload.get("items") or []
    if not items:
        return {"sent": False, "reason": "empty_items"}

    counts = summary_payload.get("countsBySource") or {}
    header = (
        f"[multifetch-intelligence-crawler] Query={summary_payload.get('query')!r} | "
        f"Total={len(items)} ({', '.join(f'{k}: {v}' for k, v in counts.items())})"
    )
    lines = [header]
    for it in items[:12]:
        lines.append(
            f"- [{it['source']}] {it['title']} ({it['keyMetric']}) {it['url']}"
        )
    text_msg = "\n".join(lines)
    payload = {
        "source": "multifetch-intelligence-crawler",
        "query": summary_payload.get("query") or "",
        "total": len(items),
        "countsBySource": counts,
        "text": text_msg,
        "content": text_msg,
        "msg_type": "text",
        "items": items[:20],
    }
    try:
        resp = requests.post(webhook_url, json=payload, timeout=timeout)
        return {"sent": resp.ok, "statusCode": resp.status_code, "total": len(items)}
    except Exception as exc:
        return {"sent": False, "error": str(exc), "total": len(items)}


def _build_polymarket_input(actor_input: Dict[str, Any]) -> Dict[str, Any]:
    shared_query = str(actor_input.get("query") or "").strip()
    pm_query = str(actor_input.get("polymarketQuery") or shared_query).strip()
    max_per_source = int(actor_input.get("maxResultsPerSource") or actor_input.get("maxResults") or 10)
    return {
        "mode": str(actor_input.get("polymarketMode") or "search").strip().lower(),
        "query": pm_query,
        "eventSlug": str(actor_input.get("polymarketEventSlug") or "").strip(),
        "maxResults": max(1, min(100, max_per_source)),
        "sortBy": str(actor_input.get("polymarketSortBy") or "volume24hr").strip(),
        "activeOnly": bool(actor_input.get("polymarketActiveOnly", True)),
        "minVolume": float(actor_input.get("polymarketMinVolume") or 0.0),
        "sinceDate": str(actor_input.get("sinceDate") or "").strip(),
        "mustIncludeKeywords": actor_input.get("polymarketMustIncludeKeywords") or [],
        "includeSubMarkets": bool(actor_input.get("polymarketIncludeSubMarkets", True)),
        "proxyUrl": str(actor_input.get("proxyUrl") or "").strip(),
    }


def _build_wechat_input(actor_input: Dict[str, Any]) -> Dict[str, Any]:
    shared_query = str(actor_input.get("query") or "").strip()
    wx_query = str(actor_input.get("wechatQuery") or shared_query).strip()
    max_per_source = int(actor_input.get("maxResultsPerSource") or actor_input.get("maxResults") or 10)
    return {
        "mode": str(actor_input.get("wechatMode") or "search").strip().lower(),
        "query": wx_query,
        "accountFilter": str(actor_input.get("wechatAccountFilter") or "").strip(),
        "articleUrls": actor_input.get("wechatArticleUrls") or [],
        "maxResults": max(1, min(50, max_per_source)),
        "sinceDate": str(actor_input.get("sinceDate") or "").strip(),
        "fetchFullContent": bool(actor_input.get("wechatFetchFullContent", True)),
        "enableCaptchaSolver": bool(actor_input.get("wechatEnableCaptchaSolver", True)),
        "allowSummaryFallback": bool(actor_input.get("wechatAllowSummaryFallback", True)),
        "maxContentChars": int(actor_input.get("wechatMaxContentChars", 5000)),
        "proxyUrl": str(actor_input.get("proxyUrl") or "").strip(),
    }


def run_unified_crawl(actor_input: Dict[str, Any]) -> Dict[str, Any]:
    """Execute one or both scrapers concurrently and return normalized combined results."""
    sources = parse_sources(actor_input.get("sources"))
    shared_query = str(actor_input.get("query") or "").strip()
    webhook_url = str(actor_input.get("webhookUrl") or "").strip()

    results_by_source: Dict[str, List[Dict[str, Any]]] = {s: [] for s in sources}
    errors: Dict[str, str] = {}

    def _run_one(src_name: str) -> List[Dict[str, Any]]:
        if src_name == "polymarket":
            raw = run_polymarket_task(_build_polymarket_input(actor_input))
            return [normalize_polymarket_record(it) for it in (raw.get("items") or [])]
        if src_name == "wechat":
            raw = run_wechat_task(_build_wechat_input(actor_input))
            return [normalize_wechat_record(it) for it in (raw.get("items") or [])]
        return []

    if len(sources) == 1:
        src = sources[0]
        try:
            results_by_source[src] = _run_one(src)
        except Exception as exc:
            errors[src] = str(exc)
    else:
        with ThreadPoolExecutor(max_workers=len(sources)) as pool:
            future_map = {pool.submit(_run_one, src): src for src in sources}
            for fut in as_completed(future_map):
                src = future_map[fut]
                try:
                    results_by_source[src] = fut.result()
                except Exception as exc:
                    errors[src] = str(exc)

    merged_items: List[Dict[str, Any]] = []
    for src in sources:
        merged_items.extend(results_by_source.get(src) or [])

    counts_by_source = {src: len(results_by_source.get(src) or []) for src in sources}
    payload: Dict[str, Any] = {
        "query": shared_query,
        "sources": sources,
        "total": len(merged_items),
        "countsBySource": counts_by_source,
        "errors": errors,
        "webhook": None,
        "resultsBySource": results_by_source,
        "items": merged_items,
    }

    if webhook_url:
        payload["webhook"] = send_unified_webhook(webhook_url, payload)

    return payload
