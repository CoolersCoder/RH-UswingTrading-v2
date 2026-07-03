# API 参考 (:8500, 前缀 /api, 可选 Bearer)

实现: `backend/app/routers/`。鉴权: `SWING2_API_TOKEN` 配置后需
`Authorization: Bearer <token>`; 留空则免鉴权 (本机自用)。

## 健康 / 大盘

| 端点 | 说明 |
|---|---|
| `GET /healthz` | `{"service":"swing2","ok":true,"paper":...,"mode":...}` (无前缀/免鉴权) |
| `GET /api/regime` | 最新大盘状态快照 (state/spy_close/ma50/ma200/dist_days_25/detail) |

## 计划与执行 (plan.py)

| 端点 | 说明 |
|---|---|
| `POST /api/plan/generate` | 手动跑盘前管道 (数据→regime→选股→plans) |
| `GET /api/plan/today` | 今日全部计划 |
| `POST /api/plan/{id}/approve` · `/skip` | 批准 / 跳过单个 |
| `POST /api/plan/approve-all` | 批准全部 proposed |
| `POST /api/execute` | 执行今日 approved (跳空过滤→风控→市价入场) |

计划状态机: `proposed → approved → executed | skipped | blocked | expired`

## 持仓 / 订单 (positions.py, orders.py)

| 端点 | 说明 |
|---|---|
| `GET /api/positions` | 持仓 + last_price + r_now (R 进度) |
| `GET /api/positions/closed?limit=` | 平仓历史 (含 exit_reason/mae/mfe) |
| `POST /api/positions/{id}/close` | 手动市价平仓 (先撤全部挂单) |
| `GET /api/orders?status=&limit=` | 本地台账 + 券商实时订单 |
| `GET /api/trades?symbol=&limit=` | 成交流水 |

## 风控 (risk.py)

| 端点 | 说明 |
|---|---|
| `GET /api/risk` | 限额配置 + 当日熔断 + 账户健康 |
| `POST /api/risk/halt` · `/resume` | kill switch 开/关 (kv 持久, 重启不丢) |

## 报表 (reports.py)

| 端点 | 说明 |
|---|---|
| `GET /api/pnl/daily?start=&end=` | 逐日已实现盈亏 + 绿日标记 |
| `GET /api/pnl/equity-curve` | EOD 权益曲线 |
| `GET /api/pnl/scorecard` | 实盘晋级记分卡 (6 项标准 + all_pass) |

## 回测 (backtest.py)

| 端点 | 说明 |
|---|---|
| `POST /api/backtest/run` | 同步跑一次 (秒级); body: start/end/t1_r/t2_r/time_stop_days/cost_bps/... |
| `GET /api/backtest` | 历史列表 |
| `GET /api/backtest/{id}` | 详情 (params+stats, git_hash 可复现) |
| `GET /api/backtest/walkforward` | Phase 1 网格缓存结果 (grid/grid2/grid3) |

## 日志 / 运维 (journal.py, admin.py)

| 端点 | 说明 |
|---|---|
| `GET /api/journal?limit=` · `POST /api/journal` | AI 简报/复盘 + 人工笔记 |
| `POST /api/admin/backfill-bars?lookback_days=` | 增量补日线 |
| `POST /api/admin/reconcile` | 手动 EOD 对账 |
| `POST /api/admin/tick` | 手动监控 tick |
| `GET /api/admin/jobs` | APScheduler 作业与 next_run |
| `GET /api/admin/data-health` | bars 行数/标的数/最新日期 |
