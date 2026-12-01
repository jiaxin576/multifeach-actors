# MultiFetch Intelligence Crawler — Polymarket + 微信公众号（综合爬取工具 & Apify Server Actor）

一个**零 API Key、零登录账号**的综合多源情报爬取工具与标准 Apify Actor，支持在**单次运行或单次 HTTP 请求中同时并发调用**两个高价值蓝海数据源（也可按需单选其一）：

1. **Polymarket 预测市场实时赔率与交易量追踪（`polymarket`）**
   - 直连公开 Gamma API，支持关键词检索（`search`）、热门 24h 成交量/流动性榜单（`trending`）、单事件深度解析（`event`）。
   - 返回标准化隐含概率（`0-100%`）、24h/总成交量、流动性、1日/7日价格变动及多子盘口明细。
2. **微信公众号文章检索与全文提取（`wechat`）**
   - 无需微信登录；兼容新版搜狗 `iWeixin` SSR 直出 `mp.weixin.qq.com` 卡片与经典 PC/WAP 双解析。
   - 支持直接抓取 `#js_content` 与图文笔记 `content_noencode` 正文、自动滑块过验（Playwright + OpenCV）及 `poc_sid` 复用缓存，并支持极速摘要模式与 Apify Proxy。

---

## 核心特性

- **一仓一 Actor，开箱即用**：根目录直接包含 `.actor/actor.json`、`Dockerfile`、`requirements.txt` 与 `src/`，在 Apify Console 导入 Git 仓库时**无需填写 Folder path**。
- **并发调度 + 故障隔离**：同时抓取 `polymarket` 与 `wechat` 时采用多线程并发；任一数据源波动不影响另一数据源正常输出。
- **统一 AI-Ready Output Schema**：每条数据均包含统一顶层字段（`source`、`id`、`title`、`url`、`authorOrCategory`、`publishedDate`、`keyMetric`、`content`、`fetchedAt`）以及完整源专属 `details` 对象。
- **双模运行（Batch Actor + Standby Server Actor）**：已配置 `"usesStandbyMode": true`，支持 Apify Readiness Probe、低延迟 HTTP JSON API 与 MCP 工具调用。
- **内置 Webhook 业务流推送**：可将合并采集结果一键推送到 Slack / Discord / 飞书 / 钉钉 / n8n。

---

## 目录结构

```text
.
├── .actor/
│   ├── actor.json              # usesStandbyMode: true + Schema 引用
│   ├── input_schema.json       # 综合表单（支持同时选 polymarket + wechat，支持分别覆盖关键词）
│   ├── output_schema.json
│   └── dataset_schema.json     # 统一多源概览表格视图
├── Dockerfile                  # 基于官方 apify/actor-python-playwright:3.12
├── requirements.txt
├── pyproject.toml
├── run_local.py                # 一键本地 CLI / Standby Server 入口
├── src/
│   ├── __init__.py
│   ├── __main__.py             # python -m src 入口
│   ├── orchestrator.py         # 并发调度引擎 + 统一 Schema 归一化 + Webhook 推送
│   ├── polymarket.py           # Polymarket Gamma API 采集模块
│   ├── wechat.py               # 微信公众号搜索与全文提取模块
│   ├── wappoc_solver.py        # 微信 wappoc_appmsgcaptcha 滑块自动过验模块
│   ├── server.py               # 统一 Standby HTTP API 服务
│   └── main.py                 # Apify Dual-Mode + 本地 CLI 入口
└── tests/
    └── test_unified_actor.py
```

---

## 本地快速使用（无需 Apify 账号）

### 1. 安装基础依赖

```bash
pip install requests beautifulsoup4
```

> 如需本地启用微信公众号滑块自动过验，可选安装：`pip install playwright opencv-python-headless numpy && playwright install chromium`。

### 2. CLI 调用示例

```bash
# 1) 同时并发调用 Polymarket + 微信公众号（共享关键词）
python3 run_local.py --query "OpenAI" --sources polymarket,wechat --limit 5 --wechat-summary-only

# 2) 同时调用两个工具，但分别使用英文 / 中文关键词（推荐跨语言调研！）
python3 run_local.py \
  --sources polymarket,wechat \
  --polymarket-query "OpenAI" \
  --wechat-query "OpenAI 大模型" \
  --limit 5 --output output/openai_combined.json

# 3) 仅调用 Polymarket 24 小时成交量热门榜
python3 run_local.py --sources polymarket --polymarket-mode trending --limit 5

# 4) 仅调用微信公众号全文抓取
python3 run_local.py --sources wechat --query "AI Agent" --limit 5

# 5) 启动统一 Standby HTTP API 服务（同时暴露组合接口与单源接口）
python3 run_local.py --serve --port 4321
```

### 3. Standby Server HTTP API 接口

启动 `--serve` 或在 Apify 开启 Server (Standby) 后可直接调用：

- `GET /crawl?q=OpenAI&sources=polymarket,wechat&limit=5` —— **同时并发爬取 2 个数据源**
- `POST /crawl` —— 传入完整 Actor Input JSON 执行综合爬取
- `GET /polymarket/search?q=OpenAI&limit=10`
- `GET /polymarket/trending?sortBy=volume24hr&limit=10`
- `GET /polymarket/event?slug=<event-slug>`
- `GET /wechat/search?q=AI+Agent&limit=10&fetchFullContent=false`
- `GET /wechat/article?url=https://mp.weixin.qq.com/s/...`
- `GET /health`

### 4. Python 代码直接导入调用

```python
from src import run_unified_crawl

res = run_unified_crawl({
    "sources": ["polymarket", "wechat"],
    "polymarketQuery": "OpenAI",
    "wechatQuery": "OpenAI 大模型",
    "maxResultsPerSource": 5,
    "wechatFetchFullContent": False,
})
print(res["countsBySource"])
for item in res["items"]:
    print(f"[{item['source']}] {item['title']} -> {item['keyMetric']}")
```

---

## 部署到 Apify Console（`https://console.apify.com/actors/new`）

1. 打开 **`https://console.apify.com/actors/new`** → 选择 **Link Git repository**。
2. 填写：
   - **Git URL**：`https://github.com/jiaxin576/apify-blueocean-actors.git`（若仓库为 Private 请配置 Deploy Key，Public 直接用 HTTPS 即可）
   - **Branch**：`main`
   - **Folder path**：留空（直接使用仓库根目录）
3. 点击 **Build** 即可完成构建，构建后既可在 Console 表单里勾选同时跑两个源，也可在 **Settings → Server (Standby)** 直接使用低延迟 API。

---

## 运行单元测试

```bash
python3 -m unittest discover -s tests -v
```
