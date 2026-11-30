"""Unit tests & Apify Actor schema validation for both actors."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
PM_DIR = ROOT / "actors" / "polymarket-odds-tracker"
WX_DIR = ROOT / "actors" / "wechat-official-account-scraper"


def _load_pkg(alias: str, pkg_dir: Path):
    """Load an actor's `src` package cleanly under a distinct module alias."""
    spec = importlib.util.spec_from_file_location(
        alias,
        pkg_dir / "src" / "__init__.py",
        submodule_search_locations=[str(pkg_dir / "src")],
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestApifySchemas(unittest.TestCase):
    """Verify both actors conform strictly to Apify Actor v1 specifications."""

    def test_actor_json_files(self) -> None:
        for actor_dir in (PM_DIR, WX_DIR):
            actor_json = actor_dir / ".actor" / "actor.json"
            self.assertTrue(actor_json.exists(), f"Missing {actor_json}")
            cfg = json.loads(actor_json.read_text(encoding="utf-8"))
            self.assertEqual(cfg["actorSpecification"], 1)
            self.assertTrue(cfg["usesStandbyMode"])
            self.assertEqual(cfg["inputSchema"], "./input_schema.json")
            self.assertEqual(cfg["outputSchema"], "./output_schema.json")
            self.assertEqual(cfg["storages"]["dataset"], "./dataset_schema.json")

            for rel in ("input_schema.json", "output_schema.json", "dataset_schema.json"):
                schema_path = actor_dir / ".actor" / rel
                self.assertTrue(schema_path.exists(), f"Missing {schema_path}")
                parsed = json.loads(schema_path.read_text(encoding="utf-8"))
                self.assertIsInstance(parsed, dict)

            self.assertTrue((actor_dir / "Dockerfile").exists())
            self.assertTrue((actor_dir / "requirements.txt").exists())


class TestPolymarketUnit(unittest.TestCase):
    def test_normalize_event(self) -> None:
        _load_pkg("pm_actor", PM_DIR)
        from pm_actor.scraper import normalize_polymarket_event  # type: ignore

        sample = {
            "id": "999",
            "slug": "openai-gpt-release",
            "title": "Will OpenAI release GPT-6 in 2026?",
            "active": True,
            "closed": False,
            "volume": "250000.5",
            "updatedAt": "2026-10-01T12:00:00Z",
            "tags": [{"label": "Tech"}],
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
        self.assertEqual(norm["eventId"], "999")
        self.assertEqual(norm["leadingOutcome"], "Yes")
        self.assertEqual(norm["leadingProbability"], 62.5)
        self.assertEqual(norm["volume24h"], 18400.0)
        self.assertEqual(norm["category"], "Tech")
        self.assertEqual(norm["url"], "https://polymarket.com/event/openai-gpt-release")


class TestWechatUnit(unittest.TestCase):
    def test_parse_iweixin_card(self) -> None:
        _load_pkg("wx_actor", WX_DIR)
        from wx_actor.scraper import WechatOfficialAccountScraper  # type: ignore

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
        self.assertEqual(items[0]["publish_date_raw"], "2026-02-06")
        self.assertTrue(items[0]["direct_mp_url"].startswith("https://mp.weixin.qq.com/s?"))
        self.assertIn("&timestamp=123", items[0]["direct_mp_url"])
        self.assertNotIn("×tamp", items[0]["direct_mp_url"])


class TestStandbyReadinessProbe(unittest.TestCase):
    """Verify Apify Standby Server readiness probe works cleanly."""

    def test_polymarket_standby_readiness(self) -> None:
        _load_pkg("pm_actor_srv", PM_DIR)
        from http.server import ThreadingHTTPServer
        from pm_actor_srv.server import PolymarketStandbyHandler  # type: ignore

        srv = ThreadingHTTPServer(("127.0.0.1", 0), PolymarketStandbyHandler)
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
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["status"], "ok")
        finally:
            srv.shutdown()
            srv.server_close()
            time.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
