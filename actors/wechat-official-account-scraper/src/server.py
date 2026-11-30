"""Apify Server Actor / Standby HTTP server for WeChat Official Account Scraper."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

from .scraper import run_wechat_task


def _parse_bool(val: str, default: bool = True) -> bool:
    if not val:
        return default
    return val.strip().lower() not in {"0", "false", "no", "off"}


class WechatStandbyHandler(BaseHTTPRequestHandler):
    """HTTP API handler supporting Apify Standby readiness probes & AI Agent / MCP requests."""

    server_version = "WechatStandbyActor/1.0"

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
            self._send_json(200, {"status": "ok", "actor": "wechat-official-account-scraper"})
            return

        if path == "/":
            self._send_json(
                200,
                {
                    "actor": "wechat-official-account-scraper",
                    "standby": True,
                    "endpoints": {
                        "GET /health": "Health check",
                        "GET /search?q=AI+Agent&limit=10&fetchFullContent=true": "Search WeChat Official Account articles",
                        "GET /article?url=https://mp.weixin.qq.com/s/...": "Extract single WeChat article full text",
                        "POST /query": "Execute full Actor input JSON payload",
                    },
                },
            )
            return

        try:
            if path == "/search":
                q = q_one("q") or q_one("query")
                account = q_one("account") or q_one("accountFilter")
                if not q and not account:
                    self._send_json(400, {"error": "Missing required query parameter: q or account"})
                    return
                task_input = {
                    "mode": "search",
                    "query": q,
                    "accountFilter": account,
                    "maxResults": int(q_one("limit") or q_one("maxResults") or 10),
                    "sinceDate": q_one("since") or q_one("sinceDate"),
                    "fetchFullContent": _parse_bool(q_one("fetchFullContent"), True),
                    "enableCaptchaSolver": _parse_bool(q_one("enableCaptchaSolver"), True),
                    "allowSummaryFallback": _parse_bool(q_one("allowSummaryFallback"), True),
                    "maxContentChars": int(q_one("maxContentChars") or 5000),
                }
                self._send_json(200, run_wechat_task(task_input))
                return

            if path == "/article":
                url = q_one("url")
                if not url:
                    self._send_json(400, {"error": "Missing required query parameter: url"})
                    return
                task_input = {
                    "mode": "article",
                    "articleUrls": [url],
                    "fetchFullContent": True,
                    "enableCaptchaSolver": _parse_bool(q_one("enableCaptchaSolver"), True),
                    "maxContentChars": int(q_one("maxContentChars") or 5000),
                }
                self._send_json(200, run_wechat_task(task_input))
                return

            self._send_json(404, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path not in {"/", "/query", "/search", "/article"}:
            self._send_json(404, {"error": f"Unknown POST endpoint: {path}"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "JSON body must be an object"})
                return
            self._send_json(200, run_wechat_task(payload))
        except json.JSONDecodeError as exc:
            self._send_json(400, {"error": f"Invalid JSON body: {exc}"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        print(f"[wechat-standby] {self.address_string()} - {format % args}")


def serve_standby(host: str = "0.0.0.0", port: int = 4322) -> None:
    """Start the threaded Standby HTTP server."""
    server = ThreadingHTTPServer((host, port), WechatStandbyHandler)
    print(f"[wechat-official-account-scraper] Standby HTTP server listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
