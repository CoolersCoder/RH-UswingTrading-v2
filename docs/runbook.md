# 运维手册 (Runbook)

## 首次部署

```bash
# 1. 后端依赖
cd backend && /Users/ray/.local/bin/python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 前端依赖
cd ../web && npm install && npm run build

# 3. 配置
cp .env.example .env
# 必填: APCA_API_KEY / APCA_API_SECRET —— 必须是【新开的专用 paper 账户】!
#       (Alpaca 后台 → Paper Trading → Generate New Keys)
#       禁止复用 RH-SwingTrade 账户 (双监控器打架, v1 事故)
# 可选: OPENROUTER_API_KEY (AI 简报), NOTIFY_SMTP_* (邮件告警)
#       旧项目 .env 有现成值: /Users/ray/Project/tradeapp/app/.env

# 4. 数据 (仓库已带 240 万行; 重建时:)
backend/.venv/bin/python scripts/copy_bars.py       # 从 v1 拷贝
backend/.venv/bin/python scripts/backfill_bars.py   # yfinance 全量回填 (~2分钟)

# 5. 启动
./run.sh     # 后端 :8500 + 前端 :8501
```

## 生产部署 (launchd 常驻, 当前方式)

```bash
./scripts/install_launchd.sh   # 安装/更新 (幂等; 会先停手动进程再接管)
```

装好后**开机自启、崩溃自动拉起** (已实测 kill -9 后 ~6 秒复活)。管理命令:

```bash
launchctl kickstart -k gui/$(id -u)/com.swing2.backend   # 重启后端 (改 .env 后用这个)
launchctl kickstart -k gui/$(id -u)/com.swing2.web       # 重启前端
launchctl bootout gui/$(id -u)/com.swing2.backend        # 卸载 (之后才能 ./run.sh 手动跑)
```

注意: launchd 托管期间 `./run.sh` 会拒绝启动 (防双实例双监控器, v1 事故);
改前端代码要先 `cd web && npm run build` 再 kickstart web。

### 失联防护 (2026-07-14 睡眠 / 07-15 断网两次静默停摆后的三层防线)

1. **防睡眠**: 后端 plist 已用 `caffeinate -s` 包裹 —— 后端活着且插电时机器
   不睡。电池供电或合盖仍会睡, 交易日别拔电源、别合盖。
2. **外部 dead man's switch** (`HEARTBEAT_URL`, .env): 每个健康 monitor tick
   GET 一次该 URL; 机器睡了/断网时本机发不出邮件, 只有外部服务能发现失联。
   到 healthchecks.io 建一个 check (Period=10 分钟, Grace=10 分钟, 只在交易
   时段告警可用 cron 型 `*/5 9-16 * * MON-FRI` America/New_York), 把 ping URL
   填进 `.env` 的 `HEARTBEAT_URL=` 后 kickstart 后端。未配置时此层静默关闭。
3. **恢复通报**: 券商连续 ≥3 个 tick 不可达再恢复后, 自动发邮件汇报失联时长,
   提醒人工核对持仓与保护腿 (失联窗口内梯子迁移/自愈/熔断都没跑)。

退市/坏数据票黑名单: `universe.add_to_blacklist("XXX", "原因")` (kv
`symbol_blacklist`) —— 从扫描宇宙和每日数据拉取中剔除, 历史 bars 保留。
已入名单: SATS (2026-07-17, EchoStar 退市后 yfinance 每天报错重试)。

## 日常操作

| 操作 | 命令 |
|---|---|
| 启动/停止 (仅未装 launchd 时) | `./run.sh` / `./stop.sh` |
| 看日志 | `tail -f logs/backend.log` `logs/web.log` |
| 健康检查 | `curl :8500/healthz` (必须回 `"service":"swing2"`) |
| 数据健康 | `curl :8500/api/admin/data-health` |
| 调度作业状态 | `curl :8500/api/admin/jobs` |
| 手动盘前管道 | `curl -X POST :8500/api/plan/generate` |
| 手动监控 tick | `curl -X POST :8500/api/admin/tick` |
| 龙头影子记分卡 | `curl :8500/api/admin/shadow-leaders` |
| 手动补跑影子扫描 | `curl -X POST :8500/api/admin/shadow-leaders/scan` |
| 紧急停机/恢复 | `curl -X POST :8500/api/risk/{halt,resume}` 或网页 /risk |
| 单元测试 | `cd backend && .venv/bin/python -m pytest` |

## 强势龙头影子轨道 —— 累计 20 个 risk_on 交易日后怎么裁决

背景与设计见 [strategy.md#强势龙头影子检验](strategy.md#强势龙头影子检验)。轨道每
交易日盘前自动积累 (只 risk_on 出手, 只记录不下单)。**裁决时钟按累计 risk_on 交易
日走, 不按日历月** —— caution/risk_off 天龙头形态待机, 日历月到期不保证有数据
(2026-07-06 上线后首两周全 caution, 观测数 0)。记分卡 `verdict_clock.ready` 亮了
按下面走:

**1. 取记分卡**
```bash
curl -s :8500/api/admin/shadow-leaders | python3 -m json.tool
```
先看 `verdict_clock` (risk_on_days/target_risk_on_days, ready=false 就继续等), 再读
三个数: `evaluated` (已评估交易数, <30 说明样本太薄别急着下结论)、`overall`
(总体 期望R/PF/胜率)、`by_setup` (rs_leader / trend_template / near_52w_high 各自)。

**2. 和主策略同期对比** (务必同口径, 别拿龙头比历史回测)
```bash
curl -s :8500/api/pnl/scorecard | python3 -m json.tool   # 主策略同期前向
```

**3. 裁决逻辑** (和 Phase 2 晋级闸门同一把尺: 期望R>0.05 / PF≥1.3 / 样本≥30 笔)
- 某套龙头形态**前向显著优于主策略且过闸** → 才有资格讨论并入实盘 (仍走「一次
  只上一个增强」纪律, 且要先补一个回测/实盘对拍测试)。
- 只有 `near_52w_high` 亮 (大概率) → 它本就是排队中的 E2, 按原计划单独上, 不动其余两套。
- 全都不过闸 (回测预期结果) → 结论落地: 纯龙头突破在本宇宙无净 alpha, 关掉影子轨道
  或继续挂着当长期对照。样本太薄 (<30) → 再等下一个 20 天 risk_on 周期。

**4. 如需临时补跑/重算** (改了形态代码或想手动触发)
```bash
curl -X POST :8500/api/admin/shadow-leaders/scan   # 扫描+写入+重评一次
```

**关掉影子轨道**: 注释掉 `scheduler.py::job_premarket` 末尾的 shadow-leaders 块即可,
不影响任何实盘逻辑 (龙头形态本就不在主 SETUPS)。

## 交易模式

`.env` 的 `TRADE_MODE`:
- `auto` — 纸面阶段: 盘前计划自动 approved, 09:35 自动入场。
- `confirm` — 半自动: 计划等网页批准 (今日页「批准/全部批准」), 10:30 未批自动过期。

## 纸面 E2E 验收清单 (Phase 2 出口, 逐项打勾)

1. [ ] `TRADE_MODE=confirm` 且不批准 → 全天零订单。
2. [ ] auto 模式入场成交后, Alpaca 后台可见两组 GTC OCO 卖单 (T1+止损 / T2+止损)。
3. [ ] **混沌测试**: 在 Alpaca 后台手动撤掉一张止损单 → 5 分钟内自愈重挂 + 告警邮件。
4. [ ] 盘中开 HALT_TRADING → 新下单全部 403, 手动平仓仍可执行。
5. [ ] 盘中重启后端 → 台账重同步, 无重复订单 (幂等 client_order_id)。
6. [ ] EOD 后 daily_pnl 与 Alpaca 账户流水一致; 平仓行有 exit_reason/holding_days。
7. [ ] 无人值守跑通完整一天: premarket→execute→ticks→time_stop→eod, 零裸仓。

## 排障

| 症状 | 排查 |
|---|---|
| 后端起不来 | `tail -30 logs/backend.log`; 常见: 端口被占 (`lsof -ti tcp:8500`) |
| /api/risk account=null | `.env` 没配 APCA 密钥, 或密钥失效 (curl Alpaca /v2/account 验证) |
| 盘前无候选 | 正常! 看 /api/regime — risk_off 就是不交易; 或当日无形态命中 |
| 裸仓告警邮件 | monitor 已自愈; 去 Alpaca 后台核对该标的挂单, 查 orders 表 role=heal* |
| yfinance 拉数失败/被限流 | 自动降级: yfinance(重试+熔断) → databento(全市场量) → alpaca(只存价格)。看 backend.log 里 "provider X 供给 N" |
| 时钟不对/作业没跑 | 调度用 America/New_York; `curl :8500/api/admin/jobs` 看 next_run |
| 节假日作业显示 skipped | 正常! `_is_trading_day` 按 Alpaca 日历跳过休市日 (kv 键 trading_day_cache 可查当日判定); 手动 `/api/admin/tick`、`/api/plan/generate` 不受此守卫限制 |
| 作业崩溃 | 会收到邮件告警 (EVENT_JOB_ERROR 监听器); 错过盘前=当天不交易 (fail-safe), 存量持仓由 GTC 止损保护 |
| DB 锁 | WAL 模式 + busy_timeout 30s; 若长锁, 找到并杀掉重复后端进程 (只允许一个!) |

## 备份

每个交易日 17:30 ET 在线备份到 `data/backups/swing2-YYYYMMDD.db` (保留 14 份, 不锁写入)。
手动: `sqlite3 data/swing2.db ".backup data/backups/manual.db"`。

## 安全边界

- `ALLOW_LIVE_TRADING=false` 时非 paper 主机一律拒绝 (broker.assert_tradable_env)。
- 风控限额只能改 `.env` + 重启 —— 故意不做网页可改。
- API 可选 Bearer (`SWING2_API_TOKEN`); 本机自用可留空。
