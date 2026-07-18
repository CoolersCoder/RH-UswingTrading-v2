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


@router.post("/plan/generate")
def generate() -> dict:
    """手动触发盘前管道 (数据 → regime → 选股 → plans)。"""
    return job_premarket()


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
    return {"id": plan_id, "status": "approved"}


@router.post("/plan/approve-all")
def approve_all() -> dict:
    day = bars.today_str()
    n = 0
    for p in store.plans_for_day(day, status="proposed"):
        store.set_plan_status(p["id"], "approved")
        n += 1
    return {"approved": n}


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
