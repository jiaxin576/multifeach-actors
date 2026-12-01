"""Unit tests & Apify Actor v1 schema validation for MultiFetch Intelligence Crawler."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request

from src.orchestrator import parse_sources, run_unified_crawl
from src.polymarket import normalize_polymarket_event
from src.server import UnifiedStandbyHandler
from src.wappoc_solver import parse_playwright_proxy
from src.wechat import WechatOfficialAccountScraper

ROOT = Path(__file__).resolve().parent.parent


class TestApifyRootSchemas(unittest.TestCase):
    """Verify root-level Apify Actor v1 configuration & schemas."""

    def test_actor_json_and_schemas(self) -> None:
        actor_json = ROOT / ".actor" / "actor.json"
        self.assertTrue(actor_json.exists())
        cfg = json.loads(actor_json.read_text(encoding="utf-8"))
        self.assertEqual(cfg["actorSpecification"], 1)
        self.assertTrue(cfg["usesStandbyMode"])
        self.assertEqual(cfg["inputSchema"], "./input_schema.json")
        self.assertEqual(cfg["outputSchema"], "./output_schema.json")
        self.assertEqual(cfg["storages"]["dataset"], "./dataset_schema.json")

        for name in ("input_schema.json", "output_schema.json", "dataset_schema.json"):
            p = ROOT / ".actor" / name
            self.assertTrue(p.exists(), f"Missing {p}")
            self.assertIsInstance(json.loads(p.read_text(encoding="utf-8")), dict)

        self.assertTrue((ROOT / "Dockerfile").exists())
        self.assertTrue((ROOT / "requirements.txt").exists())


class TestParsersAndOrchestrator(unittest.TestCase):
    def test_parse_sources(self) -> None:
        self.assertEqual(parse_sources("all"), ["polymarket", "wechat"])
        self.assertEqual(parse_sources("polymarket,wechat"), ["polymarket", "wechat"])
        self.assertEqual(parse_sources(["wechat"]), ["wechat"])
        self.assertEqual(parse_sources(None), ["polymarket", "wechat"])

    def test_parse_playwright_proxy(self) -> None:
        cfg = parse_playwright_proxy("http://auto:my_secret@proxy.apify.com:8000")
        self.assertEqual(
            cfg,
            {
                "server": "http://proxy.apify.com:8000",
                "username": "auto",
                "password": "my_secret",
            },
        )
        self.assertIsNone(parse_playwright_proxy(""))

    def test_polymarket_normalization(self) -> None:
        sample = {
            "id": "999",
            "slug": "openai-gpt-release",
            "title": "Will OpenAI release GPT-6 in 2026?",
            "active": True,
            "closed": False,
            "volume": "250000.5",
            "updatedAt": "2026-10-01T12:00:00Z",
            "tags": [{"label": "AI"}],
            "markets": [
                {
                    "id": "1001",
                    "question": "Will OpenAI release GPT-6 before Dec 31, 2026?",
                    "outcomes": '["Yes", "No"]',
                    "outcomePrices": '["0.625", "0.375"]',
                    "volumeNum": 250000.5,
                    "volume24hr": 18400.0,
                    "liquidityNum": 45000.0,
                    "oneDayPriceChange": 0.045,
                    "endDate": "2026-12-31T00:00:00Z",
                    "closed": False,
                }
            ],
        }
        norm = normalize_polymarket_event(sample)
        assert norm is not None
        self.assertEqual(norm["leadingOutcome"], "Yes")
        self.assertEqual(norm["leadingProbability"], 62.5)
        self.assertEqual(norm["category"], "AI")

    def test_wechat_iweixin_card_parser(self) -> None:
        sample_html = """
        <article class="result-card">
          <a data-log='{"linkid":"title"}' href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=123&amp;new=1">
            AI智能体应用加速落地
          </a>
          <a data-log='{"linkid":"summary"}'>
            <p>随着大模型持续突破，AI智能体热度持续提升。</p>
          </a>
          <a data-log='{"linkid":"metainfo"}'>
            <span>机器之心</span>
            <span>2026-02-06</span>
          </a>
        </article>
        """
        scraper = WechatOfficialAccountScraper(fetch_full_content=False)
        items = scraper._parse_iweixin_cards(sample_html, "https://www.sogou.com/iweixin")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "AI智能体应用加速落地")
        self.assertEqual(items[0]["account_name"], "机器之心")
        self.assertIn("&timestamp=123", items[0]["direct_mp_url"])
        self.assertNotIn("×tamp", items[0]["direct_mp_url"])

    def test_unified_concurrent_orchestrator(self) -> None:
        fake_pm = {
            "items": [
                {
                    "eventId": "pm-1",
                    "title": "OpenAI event",
                    "url": "https://polymarket.com/event/openai",
                    "category": "AI",
                    "updatedAt": "2026-11-30",
                    "leadingOutcome": "Yes",
                    "leadingProbability": 70.0,
                    "volumeTotal": 50000.0,
                    "summaryText": "Outcomes: Yes: 70.0%",
                    "fetchedAt": "2026-11-30T00:00:00Z",
                }
            ]
        }
        fake_wx = {
            "items": [
                {
                    "articleId": "wx-1",
                    "title": "OpenAI 最新动态深度解析",
                    "url": "https://mp.weixin.qq.com/s?src=11&timestamp=1",
                    "accountName": "量子位",
                    "publishDate": "2026-11-30",
                    "content": "完整正文内容...",
                    "contentLength": 1200,
                    "contentSource": "full_article",
                    "fetchedAt": "2026-11-30T00:00:00Z",
                }
            ]
        }
        with patch("src.orchestrator.run_polymarket_task", return_value=fake_pm), patch(
            "src.orchestrator.run_wechat_task", return_value=fake_wx
        ):
            res = run_unified_crawl({"query": "OpenAI", "sources": ["polymarket", "wechat"]})

        self.assertEqual(res["total"], 2)
        self.assertEqual(res["countsBySource"], {"polymarket": 1, "wechat": 1})
        self.assertEqual(res["errors"], {})
        self.assertEqual([it["source"] for it in res["items"]], ["polymarket", "wechat"])

    def test_fault_isolation_when_one_source_fails(self) -> None:
        fake_pm = {
            "items": [
                {
                    "eventId": "pm-2",
                    "title": "Surviving Polymarket Event",
                    "url": "https://polymarket.com/event/test",
                    "leadingOutcome": "No",
                    "leadingProbability": 80.0,
                    "volumeTotal": 1000.0,
                    "summaryText": "Summary",
                }
            ]
        }
        with patch("src.orchestrator.run_polymarket_task", return_value=fake_pm), patch(
            "src.orchestrator.run_wechat_task", side_effect=RuntimeError("simulated wechat block")
        ):
            res = run_unified_crawl({"query": "AI", "sources": ["polymarket", "wechat"]})

        self.assertEqual(res["total"], 1)
        self.assertEqual(res["countsBySource"]["polymarket"], 1)
        self.assertEqual(res["countsBySource"]["wechat"], 0)
        self.assertIn("wechat", res["errors"])


class TestUnifiedStandbyServer(unittest.TestCase):
    def test_readiness_probe_and_discovery(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), UnifiedStandbyHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/",
                headers={"x-apify-container-server-readiness-probe": "1"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.read(), b"ok")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["status"], "ok")
                self.assertEqual(data["sources"], ["polymarket", "wechat"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                info = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(info["standby"])
                self.assertIn("GET /crawl?q=OpenAI&sources=polymarket,wechat&limit=5", info["endpoints"])
        finally:
            srv.shutdown()
            srv.server_close()
            time.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
