# 架构

## 总览

```
┌──────────────┐  HTTP :8500 (Bearer)  ┌─────────────────────────────────┐
│ Next.js 前端 │ ────────────────────→ │ FastAPI 单体后端 (:8500)          │
│   (:8501)    │                       │  ┌ routers/ (API 层)             │
└──────────────┘                       │  ├ screener/regime (策略层)       │
                                       │  ├ executor/ladder/monitor (执行) │
                                       │  ├ risk.enforce_pre_trade (闸门)  │
                                       │  ├ APScheduler (作业编排, 进程内)  │
                                       │  └ store/db (SQLite WAL 台账)     │
                                       └───────┬──────────────┬───────────┘
                                               │ REST         │ yfinance 批量日线
                                        Alpaca paper API   (bars 表, 唯一价格真相)
```

**为什么单体**: v1 (RH-SwingTrade) 把 api/engine 拆成两个服务, 出过「两个
PositionMonitor 抢同一账户」的事故。v2 一个进程一个监控器一个账户, 结构性消灭
这类问题。

## 分层结构 (单体内部按层分包, 依赖只允许向下)

```
app/
├── main.py      入口: 中间件(request-id/全局异常兜底) + 深度 /healthz + 路由挂载
├── config.py    配置单一出口 + assert_production_safe 启动校验 + VERSION
├── routers/     API 层 (每资源一个文件)
├── services/    支撑服务: scheduler / reports / notify / ai
├── trading/     交易执行: broker / risk(唯一闸门) / executor / ladder / monitor
├── strategy/    策略纯函数: indicators / setups / regime / sizing / screener
├── data/        数据: bars / universe / providers/(yfinance→databento→alpaca)
├── core/        基础设施: db(SQLite WAL+迁移) / store(台账 CRUD)
└── backtest/    回测包 (依赖 strategy + data + core)
```

依赖方向 routers → services → trading → strategy → data → core → config;
唯一的例外是 trading.monitor 引用 services.{notify,reports} 两个叶子模块 (无环)。

## 数据流 (一个交易日)

1. **08:30 ET premarket**: yfinance 增量拉 14 天日线 → `regime.snapshot_today()`
   (SPY 200DMA + 派发日) → `screener.scan()` (流动性门→形态→打分→行业上限) →
   写 `plans` 表。auto 模式直接 approved; confirm 模式等网页批准 (10:30 过期)。
2. **09:35 execute**: `executor.execute_day()` — 跳空过滤 → `sizing.compute_position`
   → `risk.enforce_pre_trade` → 市价 DAY 单 (幂等 client_order_id)。
3. **09:40-15:55 每 5 分钟 monitor tick**: 同步成交 → 入场成交则建仓+挂 OCO 梯子
   → T1 成交则保本迁移 → 止损自愈 → 熔断评估 → MAE/MFE 标记。
4. **15:50 time_stop**: 到期持仓撤单+市价平余仓。
5. **16:15 eod**: 最终对账 → 平仓行打结果标签 (realized/return/holding_days/
   exit_reason) → `daily_pnl` (绿日标记) → 可选 AI 复盘。

## 梯子状态机 (ladder.py)

```
入场成交 (stage 0)
 ├─ OCO-A: ½仓  [限价 T1=+0.75R | 止损 stop_init]   ← 快落袋腿
 └─ OCO-B: 余仓 [限价 T2=+2R    | 止损 stop_init]   ← 跑者腿
T1 成交 → stage 1: 撤 OCO-B, 重挂 OCO-B' [T2 | 止损=保本(入场价)]
任一止损/T2/时停成交 → 平仓, monitor._finalize_position 落结果标签
```

用 OCO 而不是「全仓止损 + 半仓限价」并挂: 后者股数超过持仓, Alpaca 会拒单。

## 重试策略 (按幂等性分级, core/retrying.py)

| 调用类型 | 策略 |
|---|---|
| 券商读类 (GET 账户/持仓/订单) 与撤单/平仓 (DELETE) | 天然幂等 → 指数退避+全抖动重试 4 次; 429 尊重 Retry-After; 撤单/平仓 404 = 已达成 = 成功 |
| **下单 POST** | **绝不盲目重试** (超时时订单可能已落地)。结果不明确 → 先按 client_order_id 查单做幂等校验: 查到 = 返回原单绝不重发; 查不到才退避重试 (共 3 次)。无 client_order_id 的订单不重试 |
| 4xx 语义错误 (校验/资金/权限) | 立即抛出, 永不重试 |
| yfinance | 批间限速 + 指数退避 (8s/16s) + 连续 2 批失败熔断→流转下一级源 |
| databento | 每批指数退避 3 次 (2s 起, 封顶 20s) |
| SMTP 告警 | 重试 1 次; 最终失败只记日志, 绝不阻塞交易路径 |

## 台账一致性 (v1 教训的工程化)

- **券商是真相源**: 每个 tick 从 broker.orders()/positions() 对账, 本地台账
  只是缓存+研究数据。
- **自愈**: 活动卖单覆盖股数 < 券商持仓 → 视为裸仓, 立即按当前阶段重挂 OCO
  + 邮件告警 (`ladder.heal_missing_ladder`)。
- **幂等**: 所有单据 `client_order_id = v2-{role}-{id}`; 重复提交 (重启/重试)
  返回原单。
- **账户隔离**: positions.account_number 记录账户号, 多账户混跑不打架。

## 数据库 (data/swing2.db, WAL)

Schema 定义: `backend/app/db.py::_SCHEMA` (加列式自动迁移, 只加不减)。

| 表 | 用途 |
|---|---|
| bars | 日线 OHLCV (238万行) + 时点宇宙标记 (in_universe/screened_rank/held) |
| plans | 每日候选: 入场/止损/目标/评分/状态机 (proposed→approved→executed/skipped/blocked/expired) |
| positions | 持仓台账 + 梯子阶段 + 结果标签 (mae/mfe/exit_reason) — 归因研究的金矿 |
| orders | 券商订单镜像 (client_order_id UNIQUE = 幂等键) |
| trades | 成交流水 |
| daily_pnl | 逐日已实现盈亏 + 绿日标记 (用户 KPI) |
| regime_snapshots | 大盘状态门历史 |
| backtests | 回测结果 (params+stats+git_hash, 可复现) |
| journal_entries | AI 简报/复盘 + 人工笔记 |
| kv | 熔断锁存/宇宙缓存/网格结果等杂项状态 |

## 前端 (web/)

Next.js 15 App Router + Tailwind v3 (刻意不用 v4, 沿 v1 教训)。
- `lib/api.ts` — 唯一 fetch 出口 + 类型
- `hooks/useApi.ts` — 轮询数据 hook
- `components/ui.tsx` — Card/StatTile/Badge/Button/Empty 原语
- 设计令牌只在 `tailwind.config.ts` (Dark OLED 金融终端, ui-ux-pro-max 生成)
- 页面: `/`(今日) `/positions` `/calendar`(绿日) `/equity`(+记分卡) `/journal` `/risk` `/backtest`
