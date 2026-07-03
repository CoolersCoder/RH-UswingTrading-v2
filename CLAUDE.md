# RH-Swingtrading-v2 — Agent 入口指南

美股波段交易系统 v2：**纸面验证优先、分批止盈梯子、服务端风控唯一闸门**。
单体 FastAPI 后端 (:8500) + Next.js 前端 (:8501) + 单一 SQLite (data/swing2.db)。

> 📚 完整文档索引: [docs/INDEX.md](docs/INDEX.md) —— 找任何东西先看这里。

## 30 秒上手

```bash
./run.sh                                  # 起后端 :8500 + 前端 :8501
./stop.sh                                 # 停
cd backend && .venv/bin/python -m pytest  # 39 个单元测试
backend/.venv/bin/python scripts/run_backtest.py quick   # 冒烟回测
curl http://127.0.0.1:8500/healthz        # 应答 {"service":"swing2",...}
```

## 核心事实 (改代码前必读)

1. **券商是 Alpaca paper**（"RH" 只是命名，全系无 Robinhood）。必须用**专用新
   paper 密钥**，禁止复用 RH-SwingTrade 的账户 —— 两个监控器抢同一账户是 v1
   记录在案的事故。`.env` 里 `APCA_API_KEY/SECRET` 为空时交易功能自动降级。
2. **所有下单必经 `backend/app/risk.py::enforce_pre_trade`**。新增任何下单路径
   必须走它，没有例外。平仓类订单 (`is_entry=False`) 永远放行（可以随时减风险）。
3. **止损/止盈腿一律 GTC**（v1 教训: TIF=day 的止损隔夜静默失效 → 裸仓）。
   梯子用 **OCO 对**保证股数账本精确（全仓止损+半仓限价并挂会被 Alpaca 拒）。
4. **量能信号只用 bars 表 (yfinance 全市场量)**，绝不用 Alpaca IEX 量
   （只占全市场 ~2-3%）。
5. **回测与实盘同一套规则代码** (`setups.py` / `regime.py`)，改策略两边都要动，
   `backend/tests/` 有对拍测试。
6. **诚实第一**: Phase 1 回测 78 组参数无一通过晋级闸门（详见
   [docs/strategy.md](docs/strategy.md#phase-1-结论)）。禁止在代码/UI 出现任何
   收益保证措辞。实盘讨论的前提是记分卡全绿（`/api/pnl/scorecard`）。

## 目录地图 (分层架构, 依赖只允许向下)

| 层 | 路径 | 职责 |
|---|---|---|
| 入口 | `backend/app/main.py` | FastAPI + 中间件(request-id/异常兜底) + 深度 /healthz |
| 配置 | `backend/app/config.py` | 全部环境配置单一出口 + 启动安全校验 + VERSION |
| API | `backend/app/routers/` | 端点 (见 [docs/api.md](docs/api.md)), 只调 services/trading/strategy |
| 服务 | `backend/app/services/` | scheduler(作业) / reports(报表) / notify(告警) / ai(顾问) |
| 交易 | `backend/app/trading/` | broker / **risk(唯一下单闸门)** / executor / ladder / monitor |
| 策略 | `backend/app/strategy/` | 纯函数: indicators / setups / regime / sizing / screener |
| 数据 | `backend/app/data/` | bars / universe / providers(多源降级链) |
| 基础 | `backend/app/core/` | db(SQLite+迁移) / store(台账 CRUD) |
| 回测 | `backend/app/backtest/` | params / precompute / portfolio / stats / service |
| 前端 | `web/app/` 页面; `web/components/` 组件; `web/lib/api.ts` 唯一 fetch 出口 |
| 脚本 | `scripts/` | copy_bars / backfill_bars / run_backtest / install_launchd |
| 数据库 | `data/swing2.db` | 唯一数据库 (bars 240 万行, 2013→今) |

依赖方向: routers → services → trading → strategy → data → core → config。
反向 import = 架构违规 (services 被 trading 引用的只有 notify/reports 两个叶子)。

## 常用操作

| 要做什么 | 怎么做 |
|---|---|
| 跑 walk-forward 网格 | `backend/.venv/bin/python scripts/run_backtest.py {quick,gate,grid,grid2,grid3,v1check}` |
| 手动触发盘前管道 | `curl -X POST :8500/api/plan/generate` |
| 手动触发监控 tick | `curl -X POST :8500/api/admin/tick` |
| 紧急停机 | 网页 /risk 页, 或 `curl -X POST :8500/api/risk/halt` |
| 补历史数据 | `curl -X POST ':8500/api/admin/backfill-bars?lookback_days=30'` |
| 查调度作业 | `curl :8500/api/admin/jobs` |

## 约定

- 后端注释/文档用简体中文, 代码标识符英文。
- 数值型风控参数 `0` = 关闭该项检查 (v1 约定)。
- 幂等下单键: `v2-{role}-{id}` —— 重复提交返回原单, 永不重复下单。
- 前端组件禁止裸 hex 色值, 语义色只在 `web/tailwind.config.ts` 定义。
- 修改策略参数改 `.env`, 不要动 config.py 默认值 (那是 Phase 1 网格的选择记录)。
