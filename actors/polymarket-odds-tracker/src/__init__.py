"""Polymarket Odds Tracker - Zero-key, zero-login Apify Actor & Python library."""

from .scraper import PolymarketClient, run_polymarket_task

__all__ = ["PolymarketClient", "run_polymarket_task"]
