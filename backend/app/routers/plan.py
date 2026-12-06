"""今日计划: 生成 / 查看 / 批准 / 跳过 / 一键执行。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..core import store
from ..data import bars
from ..strategy import regime
from ..trading import executor as executor_mod
from ..services.scheduler import job_premarket

router = APIRouter(tags=["plan"])


@router.get("/regime")
def get_regime() -> dict:
    latest = regime.latest()
    if latest is None:
        snap = regime.snapshot_today()
        latest = regime.latest() or {"state": snap.state}
    return latest


def _past_execute_window() -> bool:
    """定时 execute (09:35 ET) 是否已过 —— 之后生成的计划没有作业会再碰它们。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now_et = datetime.now(ZoneInfo("America/New_York"))
    return (now_et.hour, now_et.minute) >= (9, 35)


@router.post("/plan/generate")
def generate() -> dict:
    """手动触发盘前管道 (数据 → regime → 选股 → plans)。

    定时 execute (09:35 ET) 之后手动生成的计划没有任何作业会去执行 ——
    auto 模式下 approved 计划静默搁浅到次日 expired (2026-07-13/15 共 5 个
    计划因此废掉)。故 09:35 后补跑一次 execute_day: 跳空/风控/熔断闸门照走,
    市场未开盘时 execute_day 自己会拒绝。"""
    from .. import config

    out = job_premarket()
    if config.TRADE_MODE == "auto" and "plan_ids" in out and _past_execute_window():
        out["execute"] = executor_mod.execute_day()
    return out


@router.get("/plan/today")
def today() -> dict:
    day = bars.today_str()
    return {"day": day, "plans": store.plans_for_day(day)}


@router.post("/plan/{plan_id}/approve")
def approve(plan_id: int) -> dict:
    plan = store.get_plan(plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    if plan["status"] not in ("proposed", "approved", "skipped"):
        # blocked (风控闸拒绝) 不开人工通道 —— 风控是唯一闸门
        raise HTTPException(422, f"计划状态为 {plan['status']}, 无法批准")
    if plan["status"] == "skipped":
        # 人工否决自动过滤 (跳空/宏观闸等): 允许复批但留干预痕迹, 供复盘对照
        from ..trading.executor import log_intervention

        log_intervention("reapprove_plan", symbol=plan["symbol"],
                         detail={"plan_id": plan_id,
                                 "prev_block_reason": plan["block_reason"]})
    store.set_plan_status(plan_id, "approved")
    out = {"id": plan_id, "status": "approved"}
    # 09:35 定时执行之后批准的 (多为第二级) 没有作业会再执行 → 立即走同一条执行链
    # (跳空/宏观/开盘闸 + enforce_pre_trade 风控照走; 每日新开上限已满时风控会拦截)
    if _past_execute_window():
        out["execute"] = executor_mod.execute_day()
    return out


@router.post("/plan/approve-all")
def approve_all() -> dict:
    day = bars.today_str()
    n = 0
    for p in store.plans_for_day(day, status="proposed"):
        if _tier(p) == 2:
            continue  # 第二级只能逐只人工批准
        store.set_plan_status(p["id"], "approved")
        n += 1
    return {"approved": n}


def _tier(p: dict) -> int:
    import json

    try:
        return int(json.loads(p.get("features_json") or "{}").get("tier") or 1)
    except (ValueError, TypeError):
        return 1


@router.get("/tiers")
def tiers() -> dict:
    """三级视图: 第一级 必买 / 第二级 可买可不买 / 第三级 观察。
    当日还没生成计划 (周末/盘前之前) 时, 按当前规则只读预览第一、二级, 不写库。"""
    import json

    from .. import config
    from ..core import db
    from ..strategy import screener

    day = bars.today_str()
    plans = store.plans_for_day(day)
    preview = not plans
    if preview:
        snap = regime.snapshot_today()
        held = store.open_positions()
        cap = max(0, min(config.MAX_NEW_ENTRIES_PER_DAY, snap.max_positions_allowed - len(held)))
        cands = screener.scan(snap=snap, top_k=cap + config.TIER2_N,
                              held_symbols={p["symbol"] for p in held})
        rows = [{"id": None, "symbol": c.symbol, "setup": c.setup, "score": c.score,
                 "signal_close": c.signal_close, "stop_init": c.stop_init, "target1": c.target1,
                 "target2": c.target2, "sector": c.sector, "status": "preview",
                 "reasons": c.reasons, "atr_pct": round(c.features["atr14"] / c.signal_close, 4),
                 "tier": 1 if k < cap else 2} for k, c in enumerate(cands)]
    else:
        rows = []
        for p in plans:
            f = json.loads(p.get("features_json") or "{}")
            rows.append({**{k: p[k] for k in ("id", "symbol", "setup", "score", "signal_close", "stop_init",
                                               "target1", "target2", "sector", "status", "block_reason")},
                         "reasons": f.get("reasons") or [], "tier": int(f.get("tier") or 1),
                         "atr_pct": round(f["atr14"] / p["signal_close"], 4)
                         if f.get("atr14") and p.get("signal_close") else None})
    picked = {r["symbol"] for r in rows}
    wl = db.get_kv("watchlist_latest") or {}
    t3 = []
    for it in (wl.get("items") or []) + (wl.get("catalyst_items") or []):
        if it["symbol"] in picked:
            continue
        f = it.get("features") or {}
        fd = f.get("fundamentals") or {}
        j = it.get("judgment") or {}
        t3.append({"symbol": it["symbol"], "name": fd.get("name"), "industry": fd.get("industry"),
                   "close": it.get("close"), "atr_pct": f.get("atr_pct"), "avgvol20_m": f.get("avgvol20_m"),
                   "rev_growth": fd.get("rev_growth"), "summary": j.get("summary_zh"),
                   "drop_cause": j.get("drop_cause"), "cause_evidence": j.get("cause_evidence"),
                   "veto": it.get("veto", False), "veto_reason": it.get("veto_reason"),
                   "catalyst": it.get("catalyst"), "chg_1d": f.get("chg_1d")})
    return {"day": day, "preview": preview, "max_new": config.MAX_NEW_ENTRIES_PER_DAY,
            "tier1": [r for r in rows if r["tier"] == 1], "tier2": [r for r in rows if r["tier"] == 2],
            "tier3": t3, "watchlist_day": wl.get("signal_date")}


@router.post("/plan/{plan_id}/skip")
def skip(plan_id: int) -> dict:
    from ..trading.executor import log_intervention

    plan = store.get_plan(plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    store.set_plan_status(plan_id, "skipped", "人工跳过")
    log_intervention("skip_plan", symbol=plan["symbol"], detail={"plan_id": plan_id})
    return {"id": plan_id, "status": "skipped"}


@router.post("/execute")
def execute() -> dict:
    """半自动模式的一键执行按钮 (auto 模式由 scheduler 09:35 自动调)。"""
    return executor_mod.execute_day()
