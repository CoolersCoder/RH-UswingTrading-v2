# 设计决策与三个旧项目的教训

v2 站在三个旧项目的尸体和肩膀上。每条决策都有出处。

## 从 RH-SwingTrade (v1) 继承的教训

| 教训 | v2 的落地 |
|---|---|
| 双服务 (api:8100 + engine:8101) → 双监控器抢同一账户事故 | 单体后端, 一个进程一个监控器 |
| TIF=day 的止损隔夜静默失效 → 裸仓过夜 | 止损/止盈腿一律 GTC (broker.place_oco_sell 硬编码) |
| 保护腿被撤/拒后没人发现 | 每 tick 止损自愈 + 告警 (ladder.heal_missing_ladder) |
| 共享 positions 台账跨账户打架 (5万张 502) | positions.account_number 隔离 + 必须新开专用 paper 账户 |
| 日内交易无优势 (验证后退役) | v2 不做日内 |
| 做空腿 -0.32R 期望 (KILL) | v2 只做多 |
| 基本面质量过滤反而伤动量 | v2 无基本面过滤 |
| 移动止损 = 噪音 (+3%) | v2 用保本止损 (T1 后), 不做连续移动 |
| 「每个惊艳的回测数字都死于复查」 | 回测 params+git_hash 入库可复现; 成本敏感性必测 |
| 带入场因子快照的持仓台账是最有价值资产 | positions.entry_features + mae/mfe/exit_reason 全保留 |

## 从 tradeapp 继承的教训

| 教训 | v2 的落地 |
|---|---|
| 服务端风控闸门覆盖每条下单路径 | risk.enforce_pre_trade 唯一闸门, 平仓永远放行 |
| 账户回撤熔断「绝不盲目清仓」 | 硬熔断只撤入场单+禁加风险, GTC 止损就是退出机制 |
| 慢速因子选股 alpha ≈ 0 (rank-IC 显著为负) | 不做因子打分选股; 只做形态触发 |
| kill switch 落地文件, 重启不丢 | HALT_TRADING 落 kv (risk.set_halted) |
| AI 判断昂贵且不稳定 | AI 仅顾问 (简报/复盘), 永不门控订单, 失败静默降级 |

## 从 RH-UswingTrader 继承的资产

| 资产 | v2 位置 |
|---|---|
| TradingView 对齐指标库 (Wilder RSI/ATR) | backend/app/indicators.py (原样移植) |
| 形态纯函数 (pullback/breakout) | backend/app/setups.py |
| O'Neil 派发日/FTD 择时 | backend/app/regime.py |
| 1% 固定风险仓位计算 (购买力上限) | backend/app/sizing.py |
| 诚实回测器 (次日开盘入场/止损优先/MC seed 42) | backend/app/backtest/ (扩展为组合级) |
| +1R 保本 / +2R 减半 的管理状态机 | backend/app/ladder.py (改造为 OCO 对) |
| 幂等 client_order_id 约定 | v2-{role}-{id} |
| IEX 量能只占全市场 2-3% 的警告 | 量能信号只用 yfinance bars 表 |

## v2 自己的关键决策

1. **「每天进账不亏钱」的工程化转译**: 不可能承诺不亏。设计 KPI = 绿日率最大化,
   机制 = 多仓错峰 + T1 快落袋。回测显示落袋口径 ~41% (5 天 2 天有进账),
   这是诚实数字, UI 原样展示。
2. **Phase 1 闸门失败后不硬闯**: 78 组参数全灭 → 不继续挖参 (过拟合), 选最佳
   诚实配置进纸面, 4 周前向数据做最终裁决。参数默认值记录在 config.py。
3. **OCO 对而非 bracket**: 分批梯子需要两档止盈, Alpaca bracket 只支持单档;
   两组 OCO 保证股数账本精确且每股都有止损保护。
4. **风控限额不做网页可改**: 只能改 .env + 重启 —— 防止连亏上头时手滑放大风险。
5. **回测数据的幸存者偏差**: yfinance 只能回填现存标的, 退市股缺席。远期窗口
   偏乐观, 结论以近两年窗口 + 前向纸面为准。v1 的时点宇宙标记 (in_universe)
   保留在 bars 表, 未来做无偏归因。
6. **前端设计**: ui-ux-pro-max 生成 (Dark OLED 金融终端 / Inter + JetBrains Mono
   等宽数字 / 绿涨红跌 / 语义色令牌集中在 tailwind.config.ts)。
7. **交易日守卫两层反向兜底** (2026-07-03, 独立日补休当天实弹发现): cron 的
   mon-fri 拦不住节假日/补休日。作业层 `_is_trading_day` (Alpaca 官方日历,
   kv 按日缓存) 日历拿不到时 **fail-open** (宁可空跑不漏真交易日); 订单层
   `is_market_open` 时钟检查 **fail-closed** (不确定即不下单)。两层方向相反,
   各管各的。已知残留: 早收盘日 (感恩节次日 11/27、平安夜 12/24 13:00 收盘)
   15:50 的时停作业会因闭市跳过, 余仓顺延到下一交易日退出 —— GTC 止损仍在,
   接受此暴露; 若要治本需读日历 close 字段动态调作业时间, 暂不做。

## 已知债务 / 未来工作

- 自愈重挂是「保护优先」不是「结构复原」: heal 给裸露股数挂 T2 目标 + 当前
  止损的 OCO, 不重建 T1 腿 (被愈仓位失去分批止盈, 两半都在 T2/止损/时停退出)。
  简单可靠 vs 结构精确的取舍 —— 自愈本来就只在异常态触发。2026-07-06 首日
  混沌测试实录: 该测试同时抓出 OCO 双计 bug (见 test_ladder_heal.py)。

- [x] ~~launchd 常驻部署~~ → scripts/install_launchd.sh (2026-07-03, 含 FD 8192 + KeepAlive 实测)
- [x] ~~yfinance 单点依赖~~ → backend/app/providers/ 降级链 (2026-07-03):
      yfinance(限流防御:重试+退避+熔断) → databento EQUS.SUMMARY(全市场真实量,
      未复权带拆股防护, 分红日微漂移由周度 yfinance 全量刷新治愈) → alpaca(复权价
      但 IEX 量置 NULL, 量能信号自动降级不误触发)。移植自 UswingTrader data/。
- [x] ~~时间止损单点~~ → monitor tick 15:45 后兜底 + 逾期持仓补刀告警 (2026-07-03)
- [x] ~~备份周度→每日~~ → 每交易日 17:30 在线 .backup 保留 14 份 (2026-07-03)
- [ ] 滑点报告: 对比 plans.signal_close vs trades 实际成交价, 验证 3bps 成本假设 (纸面两周后)。
- [ ] 纸面阶段结束后: 用 positions.entry_features 做形态×市况归因 (30+ 笔后)。
- [ ] regime_snapshots 只有单日快照, 未来可加历史回看页。
- [ ] 前端移动端只有侧边导航隐藏 (md:flex), 手机端底部导航未做; 告警只有邮件。
