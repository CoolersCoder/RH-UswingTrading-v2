# 文档索引 (docs/INDEX.md)

> 快速定位: 按「我想知道…」找文档。Agent 上手先读 [../CLAUDE.md](../CLAUDE.md)。

| 我想知道… | 看这里 |
|---|---|
| 系统怎么搭的、模块怎么通信 | [architecture.md](architecture.md) |
| 策略规则、参数、Phase 1 回测结论 | [strategy.md](strategy.md) |
| 怎么部署/运维/排障/E2E 验收 | [runbook.md](runbook.md) |
| API 端点清单 | [api.md](api.md) |
| 为什么这样设计 (三个旧项目的教训) | [decisions.md](decisions.md) |

## 关键文件速查

| 主题 | 文件 |
|---|---|
| 环境配置 | `/.env` (真实, gitignored) · `/.env.example` (模板+注释) · `backend/app/config.py` |
| 风控闸门 | `backend/app/trading/risk.py` |
| 梯子状态机 | `backend/app/trading/ladder.py` |
| 监控/自愈/熔断/时停兜底 | `backend/app/trading/monitor.py` |
| 多源数据链 | `backend/app/data/providers/` (yfinance→databento→alpaca) |
| 回测引擎 | `backend/app/backtest/` (包, 5 个模块) |
| 调度作业表 | `backend/app/services/scheduler.py` 模块 docstring |
| 数据库 schema | `backend/app/core/db.py` `_SCHEMA` |
| 前端设计令牌 | `web/tailwind.config.ts` |
| 回测脚本 | `scripts/run_backtest.py` (quick/gate/grid/grid2/grid3/v1check) |
| launchd 部署 | `scripts/install_launchd.sh` + `scripts/launchd/*.plist` |

## 状态速览 (2026-07-03)

- ✅ Phase 0 脚手架 + 数据 (bars 238 万行, 796 标的, 2013→今)
- ✅ Phase 1 回测闸门 —— **78 组参数无一通过, 详见 strategy.md, 这是诚实记录不是故障**
- ✅ Phase 2 执行层 + 网页 (43 单测全绿); 专用 paper 账户已连接 (净值 $100k)
- ✅ launchd 常驻 (开机自启/崩溃自动拉起, kill -9 实测复活) + 每日备份 + 时停兜底
- ✅ 多源数据链: yfinance(限流防御) → databento(全市场量, 密钥已实测) → alpaca(价格兜底)
- ⏳ Phase 3 纸面前向测试 —— 下一开盘日 (2026-07-06 周一, 7/4 假期) 自动开跑
- 实盘晋级标准: 见网页 /equity 记分卡或 `GET /api/pnl/scorecard`
- 🔬 强势龙头影子轨道 (2026-07-06 起前向观测, 不下真单): 累计 20 个 risk_on 交易日后裁决, 步骤见 [runbook.md](runbook.md#强势龙头影子轨道--累计-20-个-risk_on-交易日后怎么裁决), 设计见 strategy.md
- ❌ 高流动高波动池 (2026-12-05) 回测被否决, 不进主策略; 改作观察轨道: 每日 10 只 + DuckDuckGo 新闻 + 本地 LLM 事件分类, 前向积累 `GET /api/watchlist/scorecard`, 见 [strategy.md](strategy.md#高流动高波动池检验-2026-12-05-用户假设像-nvdaintc-这种大成交额大波动的票做短线)
- ⚠️ 回测引擎 2026-12 修正: 跳空击穿止损按开盘价成交, 以往期望R 数字偏乐观约 0.015R
