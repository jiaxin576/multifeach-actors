"""Unified Apify Server Actor / Standby HTTP API for Polymarket + WeChat Official Accounts."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

from .orchestrator import run_unified_crawl
from .polymarket import run_polymarket_task
from .wechat import run_wechat_task


def _parse_bool(val: str, default: bool = True) -> bool:
    if not val:
        return default
    return val.strip().lower() not in {"0", "false", "no", "off"}


class UnifiedStandbyHandler(BaseHTTPRequestHandler):
    """Low-latency HTTP API supporting combined multi-source queries & single-source shortcuts."""

    server_version = "MultiFetchStandbyActor/1.0"

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self) -> None:
        # Apify Standby readiness probe:
        # https://docs.apify.com/platform/actors/development/programming-interface/standby#readiness-probe
        if "x-apify-container-server-readiness-probe" in {k.lower() for k in self.headers.keys()}:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"ok")
            return

        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        def q_one(key: str, default: str = "") -> str:
            vals = qs.get(key)
            return vals[0] if vals else default

        if path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "actor": "multifetch-intelligence-crawler",
                    "sources": ["polymarket", "wechat"],
                },
            )
            return

        if path == "/":
            self._send_json(
                200,
                {
                    "actor": "multifetch-intelligence-crawler",
                    "standby": True,
                    "sources": ["polymarket", "wechat"],
                    "endpoints": {
                        "GET /health": "Health check",
                        "GET /crawl?q=OpenAI&sources=polymarket,wechat&limit=5": "Run BOTH Polymarket and WeChat crawlers concurrently",
                        "GET /polymarket/search?q=OpenAI&limit=10": "Search Polymarket events",
                        "GET /polymarket/trending?sortBy=volume24hr&limit=10": "Trending Polymarket events",
                        "GET /polymarket/event?slug=<slug>": "Single Polymarket event odds",
                        "GET /wechat/search?q=AI+Agent&limit=10&fetchFullContent=false": "Search WeChat Official Account articles",
                        "GET /wechat/article?url=https://mp.weixin.qq.com/s/...": "Extract single WeChat article full text",
                        "POST /crawl": "Execute full unified Actor input JSON payload",
                    },
                },
            )
            return

        try:
            if path in {"/crawl", "/search"}:
                task_input: Dict[str, Any] = {
                    "sources": q_one("sources") or "polymarket,wechat",
                    "query": q_one("q") or q_one("query"),
                    "polymarketQuery": q_one("polymarketQuery"),
                    "wechatQuery": q_one("wechatQuery"),
                    "maxResultsPerSource": int(q_one("limit") or q_one("maxResultsPerSource") or 10),
                    "sinceDate": q_one("since") or q_one("sinceDate"),
                    "polymarketMode": q_one("polymarketMode") or "search",
                    "polymarketSortBy": q_one("sortBy") or "volume24hr",
                    "polymarketActiveOnly": _parse_bool(q_one("activeOnly"), True),
                    "polymarketMinVolume": float(q_one("minVolume") or 0),
                    "wechatAccountFilter": q_one("account") or q_one("wechatAccountFilter"),
                    "wechatFetchFullContent": _parse_bool(q_one("fetchFullContent"), True),
                    "wechatEnableCaptchaSolver": _parse_bool(q_one("enableCaptchaSolver"), True),
                    "wechatAllowSummaryFallback": _parse_bool(q_one("allowSummaryFallback"), True),
                }
                self._send_json(200, run_unified_crawl(task_input))
                return

            if path == "/polymarket/search":
                self._send_json(
                    200,
                    run_polymarket_task(
                        {
                            "mode": "search",
                            "query": q_one("q") or q_one("query"),
                            "maxResults": int(q_one("limit") or 20),
                            "activeOnly": _parse_bool(q_one("activeOnly"), True),
                            "minVolume": float(q_one("minVolume") or 0),
                            "sinceDate": q_one("since") or q_one("sinceDate"),
                        }
                    ),
                )
                return

            if path == "/polymarket/trending":
                self._send_json(
                    200,
                    run_polymarket_task(
                        {
                            "mode": "trending",
                            "sortBy": q_one("sortBy") or "volume24hr",
                            "maxResults": int(q_one("limit") or 20),
                            "activeOnly": _parse_bool(q_one("activeOnly"), True),
                            "minVolume": float(q_one("minVolume") or 0),
                        }
                    ),
                )
                return

            if path == "/polymarket/event":
                slug = q_one("slug") or q_one("eventSlug")
                if not slug:
                    self._send_json(400, {"error": "Missing required query parameter: slug"})
                    return
                self._send_json(200, run_polymarket_task({"mode": "event", "eventSlug": slug}))
                return

            if path == "/wechat/search":
                q = q_one("q") or q_one("query")
                account = q_one("account") or q_one("accountFilter")
                if not q and not account:
                    self._send_json(400, {"error": "Missing required query parameter: q or account"})
                    return
                self._send_json(
                    200,
                    run_wechat_task(
                        {
                            "mode": "search",
                            "query": q,
                            "accountFilter": account,
                            "maxResults": int(q_one("limit") or 10),
                            "sinceDate": q_one("since") or q_one("sinceDate"),
                            "fetchFullContent": _parse_bool(q_one("fetchFullContent"), True),
                            "enableCaptchaSolver": _parse_bool(q_one("enableCaptchaSolver"), True),
                            "allowSummaryFallback": _parse_bool(q_one("allowSummaryFallback"), True),
                        }
                    ),
                )
                return

            if path == "/wechat/article":
                url = q_one("url")
                if not url:
                    self._send_json(400, {"error": "Missing required query parameter: url"})
                    return
                self._send_json(
                    200,
                    run_wechat_task(
                        {
                            "mode": "article",
                            "articleUrls": [url],
                            "fetchFullContent": True,
                            "enableCaptchaSolver": _parse_bool(q_one("enableCaptchaSolver"), True),
                        }
                    ),
                )
                return

            self._send_json(404, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path not in {"/", "/crawl", "/query", "/search"}:
            self._send_json(404, {"error": f"Unknown POST endpoint: {path}"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "JSON body must be an object"})
                return
            self._send_json(200, run_unified_crawl(payload))
        except json.JSONDecodeError as exc:
            self._send_json(400, {"error": f"Invalid JSON body: {exc}"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        print(f"[multifetch-standby] {self.address_string()} - {format % args}")


def serve_standby(host: str = "0.0.0.0", port: int = 4321) -> None:
    """Start the unified threaded Standby HTTP server."""
    server = ThreadingHTTPServer((host, port), UnifiedStandbyHandler)
    print(f"[multifetch-intelligence-crawler] Standby HTTP server listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
