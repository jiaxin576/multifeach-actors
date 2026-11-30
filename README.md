# Apify Blue-Ocean Actors (Zero-Key · Zero-Login · Dual Standard + Server Standby)

面向 Apify Store 蓝海切口打造的 **独立 Python 代码库**，精选 2 个 **完全免费、不需要任何第三方 API Key、不需要账号登录/Cookie** 的高价值数据源，按 Apify 官方 Actor 规范（含 `usesStandbyMode: true`、精准 Input/Output/Dataset Schema、Webhook 业务流推送、Dockerfile）封装，**本地可直接运行，也可直接上传至 Apify Console 变现**。

---

## 为什么选择这 2 个蓝海 Actor？

| Actor 目录 | 对应切口 | 零门槛特性 | 商业化 / AI Agent 价值 |
| :--- | :--- | :--- | :--- |
| **`actors/wechat-official-account-scraper`** | **蓝海切口 ①：非英语/中文垂类平台**（对标 Rising Stars 中文公众号抓取） | **0 API Key、0 微信登录**；兼容搜狗最新 `iWeixin` SSR 直出 + 经典 PC/WAP 双解析 + 内置 Playwright/OpenCV 滑块自动过验 | 中文深度商业/科技舆情、竞品监控、知识库采集，海外开发者极少覆盖 |
| **`actors/polymarket-odds-tracker`** | **蓝海切口 ② & ③：AI Agent 低延迟 Server Actor + 金融交易数据 + 告警流** | **0 API Key、0 钱包/登录**；直连 Polymarket 公开 Gamma API，毫秒级响应 | AI Agent 实时金融/宏观事件概率查询、MCP 工具调用、概率异动 Webhook 告警 |

---

## 仓库目录结构

```text
apify-blueocean-actors/
├── README.md
├── pyproject.toml
├── requirements.txt
├── run_local.py                                   # 一键本地运行入口（CLI & 本地 Standby Server）
├── tests/
│   └── test_actors.py                             # 单元测试 + Apify Schema 校验 + Readiness Probe 测试
└── actors/
    ├── polymarket-odds-tracker/                   # Actor 1：可直接单独部署到 Apify
    │   ├── .actor/
    │   │   ├── actor.json                         # usesStandbyMode: true
    │   │   ├── input_schema.json
    │   │   ├── output_schema.json
    │   │   └── dataset_schema.json
    │   ├── Dockerfile
    │   ├── requirements.txt
    │   ├── README.md
    │   └── src/
    │       ├── __init__.py
    │       ├── __main__.py
    │       ├── main.py                            # 自动识别 Apify Standby / Batch Run / 本地 CLI
    │       ├── scraper.py                         # 独立核心抓取与 Webhook 引擎
    │       └── server.py                          # Standby HTTP Server（含 readiness probe）
    └── wechat-official-account-scraper/           # Actor 2：可直接单独部署到 Apify
        ├── .actor/
        │   ├── actor.json                         # usesStandbyMode: true
        │   ├── input_schema.json
        │   ├── output_schema.json
        │   └── dataset_schema.json
        ├── Dockerfile
        ├── requirements.txt
        ├── README.md
        └── src/
            ├── __init__.py
            ├── __main__.py
            ├── main.py
            ├── scraper.py
            ├── server.py
            └── wappoc_solver.py                   # 自动解锁 wappoc_appmsgcaptcha 并缓存 poc_sid
```

---

## 快速上手（本地直接使用，无需 Apify 账号）

### 1. 安装基础依赖

```bash
pip install -r requirements.txt
```

> 若希望本地运行微信公众号全量正文抓取时的滑块自动过验（`wappoc_appmsgcaptcha`），可选安装：
> ```bash
> pip install playwright opencv-python-headless numpy
> playwright install chromium
> ```

### 2. 直接运行 CLI

```bash
# 1) Polymarket：按关键词搜索活跃预测盘口
python3 run_local.py polymarket --mode search --query "OpenAI" --limit 5

# 2) Polymarket：获取 24 小时交易量 Top 热门盘口
python3 run_local.py polymarket --mode trending --sort-by volume24hr --limit 5

# 3) Polymarket：启动本地 Server Actor (Standby HTTP API)
python3 run_local.py polymarket --serve --port 4321
# 测试接口：curl "http://127.0.0.1:4321/search?q=OpenAI&limit=5"

# 4) 微信公众号：极速模式（仅抓搜索元数据+摘要，毫秒级，适合高频舆情监控）
python3 run_local.py wechat --query "AI Agent" --limit 5 --summary-only

# 5) 微信公众号：全文抓取模式（访问 mp.weixin.qq.com 提取完整正文 + 自动过验）
python3 run_local.py wechat --query "AI Agent" --limit 5

# 6) 微信公众号：启动本地 Server Actor (Standby HTTP API)
python3 run_local.py wechat --serve --port 4322
# 测试接口：curl "http://127.0.0.1:4322/search?q=AI+Agent&limit=5&fetchFullContent=false"
```

### 3. 作为 Python 库直接 `import`

```python
import sys
sys.path.insert(0, "actors/polymarket-odds-tracker")
from src.scraper import run_polymarket_task

res = run_polymarket_task({
    "mode": "trending",
    "sortBy": "volume24hr",
    "maxResults": 5,
    "activeOnly": True,
})
for ev in res["items"]:
    print(ev["title"], "->", ev["leadingOutcome"], f"{ev['leadingProbability']}%")
```

---

## 如何部署到 Apify Store（对照 `https://console.apify.com/actors/new`）

本仓库中的两个目录 `actors/polymarket-odds-tracker` 和 `actors/wechat-official-account-scraper` 均为 **开箱即用的标准 Apify Actor**，支持以下两种官方创建方式：

### 方式 A：通过 Apify Console 网页直接导入 Git 仓库（最简单）

1. 将本仓库推送到你的 GitHub（公开或私有仓库均可）。
2. 打开 **`https://console.apify.com/actors/new`**。
3. 选择 **"Link Git repository"**（或创建空白 Actor 后在 **Source -> Source type** 选择 **Git repository**）：
   - **Git URL**：填入你的 GitHub 仓库地址（例如 `https://github.com/<you>/apify-blueocean-actors.git`）。
   - **Branch**：`main`
   - **Folder path（子目录路径）**：
     - 创建第 1 个 Actor 时填：`actors/polymarket-odds-tracker`
     - 创建第 2 个 Actor 时填：`actors/wechat-official-account-scraper`
4. 点击 **Build** —— Apify 会自动读取子目录下的 `.actor/actor.json`、`Dockerfile`、`input_schema.json`、`output_schema.json`、`dataset_schema.json` 并构建镜像。
5. 开启 Server Actor（Standby）与变现：
   - `.actor/actor.json` 已默认配置 `"usesStandbyMode": true`，Build 后可在 **Settings -> Server (Standby)** 看到低延迟 HTTP API 端点，并自动被 Apify MCP Server 发现供 AI Agent 调用。
   - 在 **Publication -> Monetization** 中选择 **Pay per event (PPE)** 或 **Pay per result (PPR)** 定价发布到 Apify Store。

### 方式 B：通过 Apify CLI 一键推送（推荐职业开发者）

```bash
npm install -g apify-cli
apify login

# 推送 Polymarket Actor
cd actors/polymarket-odds-tracker
apify push

# 推送微信公众号 Actor
cd ../wechat-official-account-scraper
apify push
```

---

## 运行自动化测试

```bash
python3 -m unittest discover -s tests -v
```
