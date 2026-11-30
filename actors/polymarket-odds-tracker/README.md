# Polymarket Live Odds & Volume Tracker (Server Actor / AI Agent API)

Zero API key, zero login required. Extract real-time Polymarket prediction market probabilities, 24h & total trading volume, liquidity, 1d/7d price movements, and multi-outcome sub-markets.

## Why This Actor?

- **Zero Auth & Zero Friction**: Connects directly to Polymarket's public Gamma API — no API keys, wallets, or cookies required.
- **Native Server Actor (Standby Mode)**: Sub-second HTTP JSON API built for AI Agents, MCP tools, quant dashboards, and real-time bots.
- **Strict AI-Ready Output Schema**: Clean normalized probabilities (`0-100%`), USD volume/liquidity numbers, leading outcome, and sub-market arrays.
- **Built-in Webhook Workflow**: Push threshold alerts directly to Slack, Discord, Feishu/Lark, Notion/n8n, or Zapier.

## Input Examples

### Keyword Search
```json
{
  "mode": "search",
  "query": "OpenAI",
  "maxResults": 10,
  "activeOnly": true,
  "minVolume": 10000
}
```

### Trending Top 24h Volume Markets
```json
{
  "mode": "trending",
  "sortBy": "volume24hr",
  "maxResults": 15,
  "activeOnly": true
}
```

### Standby HTTP API (Server Actor)
- `GET /search?q=OpenAI&limit=10&activeOnly=true`
- `GET /trending?sortBy=volume24hr&limit=10`
- `GET /event?slug=fed-decision-in-december`
- `POST /query` with full Actor input JSON body
