# AGENTS.md · fund-quant-tool 工程规范与口径红线

> **公开仓库警示**：本仓库（`haha0E/fund-quant-tool`）为 **Public** 仓库，**严禁将任何个人持仓份额、本金/元金额、成本、密钥或私密文件（`data/workbench.db`、`data/auth_token.txt`、`data/bark_key.txt`、`.env`、`data/shots/`、`data/cache/`）提交入 git**。

## 1. 项目定位与永久红线

- **定位**：面向场外公募基金的**信号驱动研究与调仓辅助工作台**。
- **永久非目标（绝对红线）**：**决策辅助，绝不自动交易**（不接自动申赎/下单、不做杠杆/期权衍生品/日内高频）；场外基金 T+1 且持有 `<7 天` 赎回费 1.5%，策略频率锁定**周/月级**；第一基准为「等权买入持有 + 月度再平衡」。
- **纪律修订程序**：任何策略纪律调整须先记入策略沿革日志，再修改 `data/strategy/strategy.md`。

## 2. 技术架构与部署现状

- **后端**：Python 3.12（`uv` 管理根目录 `.venv`）+ FastAPI + uvicorn + httpx + pandas + **`akshare==1.19.1`（锁版红线，勿随意升级）** + `curl-cffi`（东财 F10 TLS 指纹）+ SQLite 12 表（`data/workbench.db`，标准库 `sqlite3` 直写无 ORM，WAL 模式）+ `GZipMiddleware`。
  - 严格三层分层：`backend/app/ingest/`（**唯一允许发起外部网络请求的层**）→ `services/`（纯函数计算）→ `routers/`（编排）。
  - 测试运行：`cd backend && uv run python -m pytest tests/ -q`（保持全绿）。
- **前端**：React 18 + TypeScript 6 + Vite 8 + **Tailwind v4 + shadcn/ui + TanStack Table v9 + ECharts 6（自写 `EChart.tsx`，禁用 `echarts-for-react`）**；中性极简亮/暗双主题、红涨绿跌、`tabular-nums`；生产由 FastAPI 同源托管 `frontend/dist`。
- **生产与自动化（Windows 任务计划程序）**：
  - `FQT_Web_Server`（`backend/serve_prod.py`，`0.0.0.0:8000`，仅放行 Tailscale `100.64.0.0/10`，写接口需 `X-FQT-Token`）：**红线——只许 `end`/`run`，不改配置、不放宽 CORS、不 bind 公网**。
  - `FQT_Weekly_Refresh`（周一 09:30，`scripts/cron_call.py '/api/refresh?scope=all' POST`，失败自动 Bark）。
  - `FQT_Daily_Snapshot`（每日 10:00，`scripts/cron_call.py /api/snapshot/import POST`）。
  - `FQT_Weekly_Check`（周一 09:45，`scripts/weekly_check.py`，零 LLM 确定性周检与双周简报，仅输出公开指标与百分比权重）。
  - `scripts/dump_watchlist.py`：只读导出持仓池基金与最新前十大重仓股名单（供外部新闻哨兵调用）。

## 3. 金融数据口径与反爬红线

1. **区间收益唯一口径**：一律采用**单位净值 + 窗内分红现金口径**，**严禁使用累计净值计算区间收益**（历史分红常数会导致阻尼失真）。
2. **共同交易日对齐**：计算基金与基准超额收益前，必须先按共同交易日对齐（防范 QDII 净值天然滞后 1 天导致错位）。
3. **数据诚实与完整性闸门**：
   - 数据缺口必须显式标注，绝不脑补造假；
   - `110005` 等 `acc_nav - unit_nav` 差值存在负向漂移/份额折算的基金，指标全序列标为不采信；
   - `021030` 等 ETF 联接基金无底层股票明细属真实披露缺口，如实展示；
   - 市值一律按「份额 × 本地最新单位净值」实时派生，不冻结为静态快照。
4. **反爬路由纪律**：东财 `push2` 行情域被反爬**永不入路由**（个股/指数走新浪且个股须 `adjust=qfq`，估值走百度，F10 持仓走 `curl_cffi`）；遵守限速与当日磁盘缓存；严禁修改校验基准文件 `data/000390_weekly_nav.csv`。

## 4. 演进路线（2026-11-20 定稿）

- **产品化 v1（M1–M6）**：已全部交付常驻。
- **后续路线 A → B → C**：
  - **A（地基稳定）**：确保周一 `FQT_Weekly_Refresh` + `FQT_Weekly_Check` 连续稳定运转，补齐 `.env`（`TYPESAFE_API_KEY`）恢复 Jev 信号层；
  - **B（回测补齐）**：引入 `backtrader` 补 ROADMAP 阶段 2 回测引擎；
  - **C（场内化探索）**：定投新钱按需评估切换低费率场内 ETF（注意 QDII 溢价/IOPV）。

## 5. 高频工程避坑

- **Git 推送**：非交互 shell 下 HTTPS push 若报 `/dev/tty` 错误，使用一次性 SSH：`git push git@github.com:haha0E/fund-quant-tool.git main:main`（依赖本机代理 `127.0.0.1:7897`）。
- **本地调试**：后端开 `--reload` 绑 8000 前须先 `MSYS_NO_PATHCONV=1 schtasks /end /tn FQT_Web_Server`（调完 `/run`），或另起 `--port 8010`；VSCode 跑后端从仓库根目录启动或运行 `backend/run.py`；改前端仅需 `npm run build` 即刻生效。
- **Windows PS 5.1**：`scripts/*.ps1` 注释必须保持纯 ASCII，防 UTF-8 无 BOM 按 GBK 解析吃行导致假绿。
- **前端工程**：Vite 8 dev 须在 `vite.config.ts` 显式声明 `@/` 别名；表单校验用 `zod.safeParse`（避 `@hookform/resolvers` 依赖冲突）；保留顶层 `ErrorBoundary`。
