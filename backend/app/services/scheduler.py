"""APScheduler 作业编排 (America/New_York)。

作业表:
  08:30 一~五  premarket        增量K线 → regime 快照 → 选股 → 写 plans (+可选 AI 简报)
  09:35 一~五  execute_entries  跳空过滤 → 风控 → 市价入场
  09:40-15:55  monitor_tick     每 5 分钟: 成交同步 → 梯子迁移 → 止损自愈 → 熔断
  15:50 一~五  time_stop        到期持仓市价平余仓
  16:15 一~五  eod_reconcile    最终对账 → daily_pnl → 结果标签 (+可选 AI 复盘)
  周日 18:00   weekly           全量数据维护 + DB 备份

TRADE_MODE=confirm 时 premarket 只写 proposed 计划 (等网页批准), 10:30 过期。
交易类作业先过 _is_trading_day (Alpaca 日历): 节假日/补休日 (cron 的 mon-fri
拦不住) 整体跳过。作业异常经 EVENT_JOB_ERROR 监听器发邮件告警。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from apscheduler.events import EVENT_JOB_ERROR
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .. import config
from ..core import db, store
from ..data import bars, universe
from ..strategy import regime, screener
from ..trading import monitor
from ..trading import executor as executor_mod
from . import ai, notify, reports

log = logging.getLogger("swing2.scheduler")

_TZ = "America/New_York"
_scheduler: BackgroundScheduler | None = None


def _is_trading_day() -> bool:
    """今天是否交易日 (Alpaca 官方日历, 按日缓存到 kv)。

    cron 的 mon-fri 拦不住节假日 (如 7/4 落在周六 → 周五补休市)。没有这层,
    盘前会用陈旧数据生成废计划 + 烧 AI 调用, EOD 会给休市日写假绿日污染记分卡。
    日历拿不到时按交易日放行 (fail-open): 宁可空跑一天作业, 不能漏跑真交易日;
    订单安全由 is_market_open (fail-closed) 单独兜底, 两层方向相反, 各管各的。
    """
    day = bars.today_str()
    cache = db.get_kv("trading_day_cache") or {}
    if cache.get("day") == day:
        return bool(cache.get("is_trading_day"))
    from ..trading.broker import get_broker

    broker = get_broker()
    verdict = broker.is_trading_day(day) if broker.configured else None
    if verdict is None:
        return True
    db.set_kv("trading_day_cache", {"day": day, "is_trading_day": verdict})
    if not verdict:
        log.info("今日 %s 非交易日 (Alpaca 日历), 交易类作业整体跳过", day)
    return verdict


def job_premarket() -> dict:
    """盘前: 增量数据 → regime → 选股 → plans。"""
    from ..data import earnings

    if not _is_trading_day():
        return {"skipped": "非交易日"}
    day = bars.today_str()
    try:  # 用户每日 stockanalysis 快照入库 (失败不影响主作业)
        from ..data import sa_snapshots

        sa_snapshots.ingest()
    except Exception:  # noqa: BLE001
        log.warning("sa snapshot ingest failed", exc_info=True)
    bl = universe.blacklist()
    syms = [s for s in dict.fromkeys([*bars.symbols_in_db(), *universe.sp500_universe(),
                                      *universe.HIGH_VOL_SEED, *universe.THEME_ETFS,
                                      "SPY", "^VIX", "^VIX3M"]) if s not in bl]
    cap = bars.capture_batch(syms, lookback_days=14)
    try:  # 成交量榜里库内没有的新票 (多为新上市): 拉上市以来全部历史
        new = [s for s in universe.most_actives() if s not in set(syms) and s not in bl]
        if new:
            bars.capture_batch(new, lookback_days=800)
            log.info("premarket: most_actives 新增 %s", new)
    except Exception as exc:  # noqa: BLE001
        log.warning("most_actives step failed: %s", exc)
    try:  # trail 余仓上移止损 (用刚抓到的昨日 K 线)
        tr = executor_mod.trail_sweep(day)
        if tr.get("moved"):
            log.info("premarket: trail stops moved %s", tr["moved"])
    except Exception as exc:  # noqa: BLE001
        log.warning("trail sweep failed: %s", exc)
    earnings.refresh()  # 财报日历 (fail-open, 旧缓存兜底)
    earnings.alert_if_stale()
    snap = regime.snapshot_today()

    held = store.open_positions()
    held_syms = {p["symbol"] for p in held}
    sector_map = universe.sectors()
    held_sectors: dict[str, int] = {}
    for p in held:
        s = sector_map.get(p["symbol"], "Unknown")
        held_sectors[s] = held_sectors.get(s, 0) + 1

    capacity = max(0, min(config.MAX_NEW_ENTRIES_PER_DAY,
                          snap.max_positions_allowed - len(held)))
    # 三级: 第一级 = 前 capacity 只 (必买, auto 模式自动下单); 第二级 = 其后 TIER2_N 只合格候选
    # (可买可不买, 只能人工批准); 第三级 = 观察名单 (news_judge.run_watchlist, 不下单)
    allc = screener.scan(snap=snap, top_k=capacity + config.TIER2_N,
                         held_symbols=held_syms, held_sectors=held_sectors)
    cands, tier2 = allc[:capacity], allc[capacity:]
    auto = config.TRADE_MODE == "auto"
    ids = screener.write_plans(cands, day, auto_approve=auto, tier=1)
    screener.write_plans(tier2, day, auto_approve=False, tier=2)

    for c in cands:
        bars.mark_membership(c.symbol, day, in_universe=True,
                             screened_rank=cands.index(c) + 1)
    sec_ranks = db.get_kv("sector_momentum") or {}
    top_sectors = [s for s, r in sorted(sec_ranks.items(), key=lambda kv: kv[1])[:3]]
    ai.morning_brief({"state": snap.state, "note": snap.note,
                      "行业动量前三(资金正在涌入)": top_sectors},
                     [{"symbol": c.symbol, "setup": c.setup, "score": c.score} for c in cands])
    ai.event_radar([p["symbol"] for p in held])  # 事件雷达: 持仓的已知二元事件
    log.info("premarket %s: regime=%s cands=%d plans=%s captured=%s",
             day, snap.state, len(cands), ids, cap.get("captured"))

    # 强势龙头「影子轨道」: 只记录不下单, 与主策略同期前向对比 (strategy/leaders.py)。
    # 严格隔离: 失败绝不影响真实盘前作业。
    try:
        from ..strategy import leaders
        lead_cands = leaders.scan_leaders(snap=snap)
        logged = leaders.write_shadow_plans(lead_cands, day)
        evaluated = leaders.evaluate_pending()
        log.info("shadow-leaders %s: candidates=%d logged=%d evaluated=%d",
                 day, len(lead_cands), logged, evaluated)
    except Exception:
        log.exception("shadow-leaders 影子轨道异常 (已隔离, 不影响主作业)")

    # 高流动高波动「动能观察名单」+ 本地 LLM 新闻研判 (观察轨道, 不下单, 2026-12 重构)。
    # 同样严格隔离: LLM/新闻挂了绝不影响真实盘前作业。
    try:
        from . import news_judge
        from ..data import sentiment
        try:
            sentiment.refresh()
        except Exception:
            log.warning("CNN 恐惧贪婪刷新失败 (只影响展示)", exc_info=True)
        news_judge.evaluate_pending()
        wl = news_judge.run_watchlist(day)
        log.info("watchlist %s: pool=%s items=%d", day, wl.get("pool_size"), len(wl["items"]))
    except Exception:
        log.exception("watchlist 观察轨道异常 (已隔离, 不影响主作业)")

    # 财报提醒 + AI 简报 (财报禁入/强平规则已按用户决定关闭, 改为提醒)。隔离, 失败不影响主作业。
    try:
        from . import earnings_brief
        wl_syms = [i["symbol"] for i in (db.get_kv("watchlist_latest") or {}).get("items", [])]
        eb = earnings_brief.scan([*held_syms, *[c.symbol for c in cands], *wl_syms], held_syms, day)
        log.info("earnings briefs %s: %d within %dd", day, len(eb), config.EARNINGS_ALERT_DAYS)
    except Exception:
        log.exception("财报简报异常 (已隔离, 不影响主作业)")

    return {"day": day, "regime": snap.state, "candidates": len(cands), "plan_ids": ids}


def job_execute() -> dict:
    if not _is_trading_day():
        return {"skipped": "非交易日"}
    return executor_mod.execute_day()


def job_monitor() -> dict:
    if not _is_trading_day():
        return {"skipped": "非交易日"}
    return monitor.tick()


def job_time_stop() -> dict:
    if not _is_trading_day():
        return {"skipped": "非交易日"}
    out = executor_mod.time_stop_sweep()
    out["earnings_exit"] = executor_mod.earnings_exit_sweep()
    return out


def job_expire_stale_plans() -> None:
    """confirm 模式: 10:30 还没批准的计划过期; 顺带清理过去日期遗留的未执行计划
    (休市日/执行故障留下的 approved 计划不该永远挂着)。"""
    if not _is_trading_day():
        return
    day = bars.today_str()
    for p in store.plans_for_day(day, status="proposed"):
        store.set_plan_status(p["id"], "expired", "10:30 前未获批准")
    # 区分两种过期: proposed=人没批; approved=已批准却没被执行 (生成晚于
    # 执行窗口 / 执行作业故障) —— 后者是系统问题, 复盘时必须能一眼分辨。
    db.execute(
        "UPDATE plans SET status = 'expired', block_reason = '已批准但未被执行 (生成晚于执行窗口或执行作业故障)' "
        "WHERE trade_date < ? AND status = 'approved'", (day,))
    db.execute(
        "UPDATE plans SET status = 'expired', block_reason = '交易日已过, 未获批准' "
        "WHERE trade_date < ? AND status = 'proposed'", (day,))


def job_eod() -> dict:
    if not _is_trading_day():
        return {"skipped": "非交易日"}
    out = monitor.eod_reconcile()
    out["backfill"] = reports.backfill_missing_daily_pnl()["backfilled"]
    day = bars.today_str()
    closed_today = [dict(r) for r in db.query(
        "SELECT symbol, realized_pnl, return_pct, holding_days, exit_reason "
        "FROM positions WHERE closed_date = ?", (day,))]
    ai.post_mortem(closed_today)
    return out


def job_backup() -> dict:
    """每日 DB 备份 (在线 .backup, 保留 14 份) —— K线可重拉, 交易台账丢了没处哭。"""
    import sqlite3

    backup_dir = Path(config.DB_PATH).parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    dest = backup_dir / f"swing2-{stamp}.db"
    src = sqlite3.connect(config.DB_PATH)
    try:
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)  # 在线备份, 不锁写入
        dst.close()
    finally:
        src.close()
    backups = sorted(backup_dir.glob("swing2-*.db"))
    for old in backups[:-14]:
        old.unlink()
    return {"backup": str(dest), "kept": min(len(backups), 14)}


def job_weekly_review() -> dict:
    """周日 19:00: AI 周度复盘教练 (数据维护作业之后跑, 台账已是最终态)。"""
    from . import coach

    text = coach.weekly_review()
    return {"generated": text is not None}


def job_weekly() -> dict:
    """周日: 全量增量刷新 + 宇宙/行业更新 + 日志轮转 (备份已由每日作业负责)。"""
    bl = universe.blacklist()
    syms = [s for s in dict.fromkeys([*bars.symbols_in_db(), *universe.sp500_universe(),
                                      "SPY"]) if s not in bl]
    cap = bars.capture_batch(syms, lookback_days=30)
    universe.sp500_universe(refresh_days=0)
    universe.sectors(refresh_days=0)
    rotated = _rotate_logs()
    return {"captured": cap.get("captured"), "by_provider": cap.get("by_provider"),
            "logs_rotated": rotated}


def _rotate_logs(max_mb: int = 50, keep: int = 4) -> list[str]:
    """超过 max_mb 的日志 gzip 归档, 保留最近 keep 份。截断而非删除 —
    launchd 持有的文件描述符继续有效, 不用重启服务。"""
    import gzip
    import shutil as _shutil

    rotated = []
    log_dir = config.REPO_ROOT / "logs"
    for f in log_dir.glob("*.log"):
        if not f.exists() or f.stat().st_size < max_mb * 1024 * 1024:
            continue
        stamp = datetime.now().strftime("%Y%m%d")
        gz = log_dir / f"{f.stem}-{stamp}.log.gz"
        with open(f, "rb") as src, gzip.open(gz, "wb") as dst:
            _shutil.copyfileobj(src, dst)
        f.write_text("")
        rotated.append(gz.name)
        old = sorted(log_dir.glob(f"{f.stem}-*.log.gz"))
        for stale in old[:-keep]:
            stale.unlink()
    return rotated


def _on_job_error(event) -> None:
    """作业崩溃告警: APScheduler 默认只写日志, 没人看日志 = 静默停摆。
    错过盘前 = 当天不交易 (fail-safe), 但必须让人知道。"""
    log.error("job %s crashed: %s", event.job_id, event.exception)
    try:
        notify.alert(
            f"调度作业 {event.job_id} 异常: {event.exception}\n\n"
            "作业将按日程自动重试; 详见 logs/backend.log。存量持仓由 GTC 止损保护。",
            subject=f"swing2 告警: 作业 {event.job_id} 失败")
    except Exception:
        log.exception("job error alert failed")


def start() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    sch = BackgroundScheduler(timezone=_TZ)
    sch.add_listener(_on_job_error, EVENT_JOB_ERROR)
    wd = "mon-fri"
    sch.add_job(job_premarket, CronTrigger(day_of_week=wd, hour=8, minute=30, timezone=_TZ),
                id="premarket", misfire_grace_time=1800)
    sch.add_job(job_execute, CronTrigger(day_of_week=wd, hour=9, minute=35, timezone=_TZ),
                id="execute", misfire_grace_time=600)
    sch.add_job(job_monitor, CronTrigger(day_of_week=wd, hour="9-15", minute="*/5", timezone=_TZ),
                id="monitor", misfire_grace_time=120)
    sch.add_job(job_expire_stale_plans, CronTrigger(day_of_week=wd, hour=10, minute=30, timezone=_TZ),
                id="expire_plans", misfire_grace_time=600)
    sch.add_job(job_time_stop, CronTrigger(day_of_week=wd, hour=15, minute=50, timezone=_TZ),
                id="time_stop", misfire_grace_time=300)
    sch.add_job(job_eod, CronTrigger(day_of_week=wd, hour=16, minute=15, timezone=_TZ),
                id="eod", misfire_grace_time=3600)
    sch.add_job(job_backup, CronTrigger(day_of_week=wd, hour=17, minute=30, timezone=_TZ),
                id="backup", misfire_grace_time=7200)
    sch.add_job(job_weekly, CronTrigger(day_of_week="sun", hour=18, minute=0, timezone=_TZ),
                id="weekly", misfire_grace_time=7200)
    sch.add_job(job_weekly_review, CronTrigger(day_of_week="sun", hour=19, minute=0, timezone=_TZ),
                id="weekly_review", misfire_grace_time=7200)
    sch.start()
    _scheduler = sch
    log.info("scheduler started (%s), jobs: %s", _TZ, [j.id for j in sch.get_jobs()])


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def jobs_status() -> list[dict]:
    if _scheduler is None:
        return []
    return [{"id": j.id, "next_run": str(j.next_run_time)} for j in _scheduler.get_jobs()]
