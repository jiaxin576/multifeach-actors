"""Core Polymarket Gamma API client (zero API key, zero login required)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_optional_float(val: Any) -> Optional[float]:
    try:
        if val is None or val == "":
            return None
        return round(float(val), 6)
    except (TypeError, ValueError):
        return None


def _parse_iso_date(raw: Any) -> str:
    """Normalize ISO timestamp string to YYYY-MM-DD."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else ""


def _parse_json_list(raw: Any) -> List[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            return []
    return []


def _extract_slug(slug_or_url: str) -> str:
    raw = str(slug_or_url or "").strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://"):
        path = urlparse(raw).path.strip("/")
        parts = [p for p in path.split("/") if p]
        if "event" in parts:
            idx = parts.index("event")
            if idx + 1 < len(parts):
                return parts[idx + 1]
        return parts[-1] if parts else ""
    return raw.strip("/")


def _parse_outcomes(market: Dict[str, Any]) -> List[Dict[str, Any]]:
    names = _parse_json_list(market.get("outcomes"))
    prices = _parse_json_list(market.get("outcomePrices"))
    outcomes: List[Dict[str, Any]] = []
    for name, price_raw in zip(names, prices):
        price = _safe_float(price_raw, default=-1.0)
        if price < 0:
            continue
        outcomes.append(
            {
                "name": str(name).strip(),
                "price": round(price, 4),
                "probability": round(price * 100.0, 2),
            }
        )
    outcomes.sort(key=lambda x: x["probability"], reverse=True)
    return outcomes


def normalize_polymarket_event(
    event: Dict[str, Any],
    *,
    include_sub_markets: bool = True,
) -> Optional[Dict[str, Any]]:
    """Transform raw Polymarket Gamma API event JSON into a strict, AI-ready schema."""
    if not isinstance(event, dict):
        return None
    title = str(event.get("title") or "").strip()
    if not title:
        return None

    slug = str(event.get("slug") or "").strip()
    url = f"https://polymarket.com/event/{slug}" if slug else str(event.get("url") or "").strip()
    event_id = str(event.get("id") or "").strip()

    raw_markets = event.get("markets") if isinstance(event.get("markets"), list) else []
    valid_markets = [m for m in raw_markets if isinstance(m, dict)]
    open_markets = [m for m in valid_markets if not m.get("closed")]
    ranked_pool = open_markets if open_markets else valid_markets
    ranked_pool.sort(
        key=lambda m: _safe_float(m.get("volumeNum") or m.get("volume")),
        reverse=True,
    )
    primary_market = ranked_pool[0] if ranked_pool else {}

    outcomes = _parse_outcomes(primary_market) if primary_market else []
    leading_outcome = outcomes[0]["name"] if outcomes else ""
    leading_prob = outcomes[0]["probability"] if outcomes else 0.0

    # Aggregate volume & liquidity cleanly
    vol_total = _safe_float(event.get("volume"))
    if vol_total <= 0 and primary_market:
        vol_total = _safe_float(primary_market.get("volumeNum") or primary_market.get("volume"))

    vol_24h = _safe_float(event.get("volume24hr"))
    if vol_24h <= 0:
        vol_24h = sum(_safe_float(m.get("volume24hr")) for m in valid_markets)

    liquidity = _safe_float(event.get("liquidity"))
    if liquidity <= 0:
        liquidity = sum(_safe_float(m.get("liquidityNum") or m.get("liquidity")) for m in valid_markets)

    tags = event.get("tags") if isinstance(event.get("tags"), list) else []
    category = ""
    for t in tags:
        if isinstance(t, dict) and t.get("label"):
            category = str(t["label"]).strip()
            break

    question = str(primary_market.get("question") or event.get("description") or title).strip()
    end_date = _parse_iso_date(primary_market.get("endDate") or event.get("endDate"))
    updated_at = _parse_iso_date(
        event.get("updatedAt") or primary_market.get("updatedAt") or event.get("createdAt")
    )
    price_change_1d = _safe_optional_float(primary_market.get("oneDayPriceChange"))
    price_change_1wk = _safe_optional_float(primary_market.get("oneWeekPriceChange"))

    sub_markets_out: List[Dict[str, Any]] = []
    if include_sub_markets and valid_markets:
        for m in ranked_pool[:20]:
            m_outcomes = _parse_outcomes(m)
            sub_markets_out.append(
                {
                    "marketId": str(m.get("id") or ""),
                    "question": str(m.get("question") or m.get("groupItemTitle") or "").strip(),
                    "groupItemTitle": str(m.get("groupItemTitle") or "").strip(),
                    "active": bool(m.get("active", not m.get("closed", False))),
                    "closed": bool(m.get("closed", False)),
                    "volume": round(_safe_float(m.get("volumeNum") or m.get("volume")), 2),
                    "volume24h": round(_safe_float(m.get("volume24hr")), 2),
                    "liquidity": round(_safe_float(m.get("liquidityNum") or m.get("liquidity")), 2),
                    "oneDayPriceChange": _safe_optional_float(m.get("oneDayPriceChange")),
                    "outcomes": m_outcomes,
                }
            )

    outcomes_str = ", ".join(f"{o['name']}: {o['probability']:.1f}%" for o in outcomes)
    summary_parts = [question if question != title else ""]
    if outcomes_str:
        summary_parts.append(f"Outcomes: {outcomes_str}")
    metrics = []
    if vol_24h > 0:
        metrics.append(f"24h Vol: ${vol_24h:,.0f}")
    if vol_total > 0:
        metrics.append(f"Total Vol: ${vol_total:,.0f}")
    if liquidity > 0:
        metrics.append(f"Liquidity: ${liquidity:,.0f}")
    if end_date:
        metrics.append(f"End Date: {end_date}")
    if metrics:
        summary_parts.append(" | ".join(metrics))

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    is_closed = bool(event.get("closed", False))
    is_active = bool(event.get("active", not is_closed)) and not is_closed

    return {
        "eventId": event_id,
        "slug": slug,
        "title": title,
        "question": question,
        "url": url,
        "category": category,
        "active": is_active,
        "closed": is_closed,
        "endDate": end_date,
        "updatedAt": updated_at,
        "volumeTotal": round(vol_total, 2),
        "volume24h": round(vol_24h, 2),
        "liquidity": round(liquidity, 2),
        "leadingOutcome": leading_outcome,
        "leadingProbability": leading_prob,
        "priceChange1d": price_change_1d,
        "priceChange1wk": price_change_1wk,
        "outcomes": outcomes,
        "marketsCount": len(valid_markets),
        "subMarkets": sub_markets_out,
        "summaryText": "\n".join(p for p in summary_parts if p),
        "fetchedAt": fetched_at,
    }


class PolymarketClient:
    """Zero-key HTTP client for Polymarket Gamma public API."""

    def __init__(
        self,
        timeout: int = 15,
        retries: int = 2,
        proxy_url: str = "",
    ) -> None:
        self.timeout = timeout
        self.retries = max(0, retries)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": DEFAULT_UA,
                "Accept": "application/json",
            }
        )
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    def _get_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{GAMMA_BASE_URL}{path}"
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                last_exc = exc
                if attempt < self.retries:
                    time.sleep(0.6 * (attempt + 1))
        raise RuntimeError(f"Polymarket API request failed ({url}): {last_exc}")

    def search_events(
        self,
        query: str,
        *,
        limit: int = 20,
        active_only: bool = True,
        min_volume: float = 0.0,
        since_date: str = "",
        must_include_keywords: Optional[List[str]] = None,
        include_sub_markets: bool = True,
    ) -> List[Dict[str, Any]]:
        clean_q = re.sub(r"\bOR\b", " ", str(query or "")).strip()
        if not clean_q:
            return []

        fetch_cap = min(100, max(30, limit * 2))
        data = self._get_json(
            "/public-search",
            params={"q": clean_q, "limit_per_type": fetch_cap},
        )
        raw_events = data.get("events") if isinstance(data, dict) else []
        return self._filter_and_normalize(
            raw_events if isinstance(raw_events, list) else [],
            limit=limit,
            active_only=active_only,
            min_volume=min_volume,
            since_date=since_date,
            must_include_keywords=must_include_keywords,
            include_sub_markets=include_sub_markets,
        )

    def get_trending_events(
        self,
        *,
        limit: int = 20,
        sort_by: str = "volume24hr",
        active_only: bool = True,
        min_volume: float = 0.0,
        since_date: str = "",
        must_include_keywords: Optional[List[str]] = None,
        include_sub_markets: bool = True,
    ) -> List[Dict[str, Any]]:
        allowed_sorts = {"volume24hr", "volume", "liquidity", "createdAt"}
        order_field = sort_by if sort_by in allowed_sorts else "volume24hr"
        params: Dict[str, Any] = {
            "order": order_field,
            "ascending": "false",
            "limit": min(100, max(limit * 2, 25)),
        }
        if active_only:
            params["active"] = "true"
            params["closed"] = "false"

        raw_events = self._get_json("/events", params=params)
        return self._filter_and_normalize(
            raw_events if isinstance(raw_events, list) else [],
            limit=limit,
            active_only=active_only,
            min_volume=min_volume,
            since_date=since_date,
            must_include_keywords=must_include_keywords,
            include_sub_markets=include_sub_markets,
        )

    def get_event_by_slug(
        self,
        slug_or_url: str,
        *,
        include_sub_markets: bool = True,
    ) -> Optional[Dict[str, Any]]:
        slug = _extract_slug(slug_or_url)
        if not slug:
            return None
        data = self._get_json(f"/events/slug/{slug}")
        if isinstance(data, dict) and data.get("title"):
            return normalize_polymarket_event(data, include_sub_markets=include_sub_markets)
        return None

    @staticmethod
    def _filter_and_normalize(
        raw_events: List[Dict[str, Any]],
        *,
        limit: int,
        active_only: bool,
        min_volume: float,
        since_date: str,
        must_include_keywords: Optional[List[str]],
        include_sub_markets: bool,
    ) -> List[Dict[str, Any]]:
        since_clean = _parse_iso_date(since_date)
        kw_list = [k.strip().lower() for k in (must_include_keywords or []) if k and k.strip()]
        seen_ids: set[str] = set()
        results: List[Dict[str, Any]] = []

        for raw in raw_events:
            item = normalize_polymarket_event(raw, include_sub_markets=include_sub_markets)
            if not item:
                continue
            dedup_key = item["eventId"] or item["slug"] or item["title"]
            if dedup_key in seen_ids:
                continue
            seen_ids.add(dedup_key)

            if active_only and item["closed"]:
                continue
            if min_volume > 0 and item["volumeTotal"] < min_volume:
                continue
            if since_clean and item["updatedAt"] and item["updatedAt"] < since_clean:
                continue
            if kw_list:
                haystack = f"{item['title']} {item['question']}".lower()
                if not any(kw in haystack for kw in kw_list):
                    continue

            results.append(item)
            if len(results) >= limit:
                break

        return results


def send_webhook_notification(
    webhook_url: str,
    items: List[Dict[str, Any]],
    *,
    alert_min_probability: float = 0.0,
    source_label: str = "polymarket-odds-tracker",
    timeout: int = 10,
) -> Dict[str, Any]:
    """Push matching prediction market alerts to Slack / Discord / Feishu / n8n webhooks."""
    if not webhook_url or not webhook_url.startswith(("http://", "https://")):
        return {"sent": False, "reason": "no_webhook_url"}

    matched = [
        it for it in items if float(it.get("leadingProbability") or 0.0) >= alert_min_probability
    ]
    if not matched:
        return {"sent": False, "reason": "no_items_above_threshold"}

    lines = [f"[{source_label}] {len(matched)} Polymarket event(s) matched:"]
    for it in matched[:10]:
        lines.append(
            f"- {it['title']} | {it['leadingOutcome']}: {it['leadingProbability']:.1f}% "
            f"| Vol: ${it['volumeTotal']:,.0f} | {it['url']}"
        )
    text_msg = "\n".join(lines)

    payload: Dict[str, Any] = {
        "source": source_label,
        "matchedCount": len(matched),
        "text": text_msg,       # Slack / generic
        "content": text_msg,    # Discord
        "msg_type": "text",     # Feishu / Lark compatible
        "items": matched[:20],
    }
    try:
        resp = requests.post(webhook_url, json=payload, timeout=timeout)
        return {"sent": resp.ok, "statusCode": resp.status_code, "matchedCount": len(matched)}
    except Exception as exc:
        return {"sent": False, "error": str(exc), "matchedCount": len(matched)}


def run_polymarket_task(actor_input: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a complete Polymarket scraping task from an Apify-compatible input dict."""
    mode = str(actor_input.get("mode") or "search").strip().lower()
    query = str(actor_input.get("query") or "").strip()
    event_slug = str(actor_input.get("eventSlug") or "").strip()
    max_results = max(1, min(100, int(actor_input.get("maxResults") or 20)))
    sort_by = str(actor_input.get("sortBy") or "volume24hr").strip()
    active_only = bool(actor_input.get("activeOnly", True))
    min_volume = _safe_float(actor_input.get("minVolume"), 0.0)
    since_date = str(actor_input.get("sinceDate") or "").strip()
    must_include = actor_input.get("mustIncludeKeywords") or []
    if isinstance(must_include, str):
        must_include = [s.strip() for s in must_include.split(",") if s.strip()]
    include_sub_markets = bool(actor_input.get("includeSubMarkets", True))
    webhook_url = str(actor_input.get("webhookUrl") or "").strip()
    alert_min_prob = _safe_float(actor_input.get("alertMinProbability"), 0.0)
    proxy_url = str(actor_input.get("proxyUrl") or "").strip()

    client = PolymarketClient(proxy_url=proxy_url)

    if mode == "event" and event_slug:
        single = client.get_event_by_slug(event_slug, include_sub_markets=include_sub_markets)
        items = [single] if single else []
    elif mode == "trending" or (mode == "search" and not query):
        mode = "trending"
        items = client.get_trending_events(
            limit=max_results,
            sort_by=sort_by,
            active_only=active_only,
            min_volume=min_volume,
            since_date=since_date,
            must_include_keywords=must_include,
            include_sub_markets=include_sub_markets,
        )
    else:
        items = client.search_events(
            query,
            limit=max_results,
            active_only=active_only,
            min_volume=min_volume,
            since_date=since_date,
            must_include_keywords=must_include,
            include_sub_markets=include_sub_markets,
        )

    webhook_result = None
    if webhook_url:
        webhook_result = send_webhook_notification(
            webhook_url,
            items,
            alert_min_probability=alert_min_prob,
        )

    return {
        "mode": mode,
        "query": query,
        "total": len(items),
        "webhook": webhook_result,
        "items": items,
    }
