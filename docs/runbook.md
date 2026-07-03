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
Mac 休眠时作业不跑, 唤醒后 5 分钟宽限内的 monitor tick 会补 (时停另有兜底);
交易时段建议系统设置里关掉自动休眠 (或 `caffeinate -s`)。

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
| 紧急停机/恢复 | `curl -X POST :8500/api/risk/{halt,resume}` 或网页 /risk |
| 单元测试 | `cd backend && .venv/bin/python -m pytest` |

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
