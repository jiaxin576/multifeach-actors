# WeChat Official Account Article Search & Full-Text Scraper (微信公众号搜索与全文提取)

Zero API key, zero WeChat login required. Search Chinese WeChat Official Account (微信公众号) articles via Sogou WeChat and extract clean full article text directly from `mp.weixin.qq.com`.

## Why This Actor?

- **Non-English Blue-Ocean Vertical**: High-demand Chinese content intelligence for AI Agents, market research, brand monitoring, and financial/tech sentiment analysis.
- **Zero Auth & Dual Parser**: Automatically supports Sogou's latest `iWeixin` SSR direct links AND classic PC/WAP endpoints with dynamic `/link` signature resolution.
- **Full-Text Extraction + Auto Captcha Recovery**: Extracts `#js_content` and WeChat image-text notes (`content_noencode`), with built-in Playwright + OpenCV solver for `wappoc_appmsgcaptcha` and reusable `poc_sid` caching.
- **Native Server Actor (Standby Mode) + Webhook Push**: Call via low-latency HTTP JSON API or push matching articles directly to Slack / Feishu / DingTalk / n8n.

## Input Examples

### Keyword Search + Full Text
```json
{
  "mode": "search",
  "query": "AI Agent",
  "maxResults": 10,
  "fetchFullContent": true,
  "allowSummaryFallback": true
}
```

### Direct Article Extraction
```json
{
  "mode": "article",
  "articleUrls": [
    "https://mp.weixin.qq.com/s/..."
  ],
  "fetchFullContent": true
}
```

### Standby HTTP API (Server Actor)
- `GET /search?q=AI+Agent&limit=10&fetchFullContent=false`
- `GET /article?url=https://mp.weixin.qq.com/s/...`
- `POST /query` with full Actor input JSON body
