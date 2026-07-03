"""周度复盘教练 —— AI 通读一周台账, 写不留情面的复盘报告。

数据源全在台账里: 平仓行 (entry_features/exit_reason/mae/mfe) + daily_pnl +
干预日志 + 滑点 (计划参考价 vs 实际成交价)。人做周复盘会疲劳和选择性失明,
AI 每周不知疲倦地读完每一行。

铁律: 只输出解读, 永不下单/改参数/门控 —— 报告落 journal (kind=ai_weekly) + 邮件。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta

from .. import config
from ..core import db, store
from . import ai, notify

log = logging.getLogger("swing2.coach")


def entry_slippage_bps(plan: dict, fill_price: float) -> float | None:
    """入场滑点 (基点): 实际成交 vs 计划参考价 (执行时的最新价)。正 = 买贵了。"""
    ref = plan.get("entry_price")  # executor 执行时记录的参考价
    if not ref or not fill_price:
        return None
    return (fill_price / ref - 1) * 10_000


def _week_range(days: int = 7) -> tuple[str, str]:
    end = date.today()
    return (end - timedelta(days=days)).isoformat(), end.isoformat()


def gather_week_data(days: int = 7) -> dict:
    """汇集一周的全部复盘素材 (纯数据, 可单测)。"""
    start, end = _week_range(days)

    closed = [dict(r) for r in db.query(
        "SELECT symbol, plan_id, realized_pnl, return_pct, holding_days, mae, mfe, "
        "exit_reason, mgmt_stage, closed_date, entry_features "
        "FROM positions WHERE status='closed' AND closed_date >= ? AND closed_date <= ? "
        "AND exit_reason != 'end' ORDER BY closed_date", (start, end))]
    for c in closed:
        try:
            c["entry_features"] = json.loads(c.pop("entry_features") or "{}")
        except (json.JSONDecodeError, TypeError):
            c["entry_features"] = {}

    pnl_days = [dict(r) for r in db.query(
        "SELECT day, realized_pnl, equity_close, entries_count, exits_count, breaker_state "
        "FROM daily_pnl WHERE day >= ? AND day <= ? ORDER BY day", (start, end))]

    interventions = [dict(r) for r in db.query(
        "SELECT day, symbol, text, meta FROM journal_entries "
        "WHERE kind='intervention' AND day >= ? AND day <= ? ORDER BY id", (start, end))]

    # 滑点: 本周 executed 的计划 vs 入场成交价
    slippages = []
    for row in db.query(
        "SELECT p.id, p.symbol, p.entry_price, t.price AS fill "
        "FROM plans p JOIN trades t ON t.role='entry' AND t.side='buy' "
        "AND t.position_id IN (SELECT id FROM positions WHERE plan_id = p.id) "
        "WHERE p.status='executed' AND p.trade_date >= ? AND p.trade_date <= ?",
            (start, end)):
        bps = entry_slippage_bps(dict(row), row["fill"])
        if bps is not None:
            slippages.append({"symbol": row["symbol"], "slippage_bps": round(bps, 1)})

    open_now = [{"symbol": p["symbol"], "stage": p["mgmt_stage"]} for p in store.open_positions()]

    return {"period": f"{start}..{end}", "closed_trades": closed, "daily_pnl": pnl_days,
            "interventions": interventions, "entry_slippage": slippages,
            "open_positions": open_now}


def weekly_review(days: int = 7) -> str | None:
    """生成周度复盘报告 → journal (ai_weekly) + 邮件。无 AI 密钥时返回 None。"""
    data = gather_week_data(days)
    n_trades = len(data["closed_trades"])
    if n_trades == 0 and not data["daily_pnl"]:
        text = "本周无交易、无持仓活动 —— 空仓等待也是策略的一部分, 无需复盘。"
    else:
        prompt = (
            "你是一位不留情面的波段交易复盘教练。以下是本周的完整交易台账数据 (JSON):\n"
            f"{json.dumps(data, ensure_ascii=False, default=str)[:8000]}\n\n"
            "用简体中文写一份周度复盘报告, 按以下结构, 全部基于数据说话:\n"
            "【本周成绩单】笔数/胜率/净额/绿日数, 一句总评\n"
            "【归因】哪种形态(entry_features 里的 setup 线索)/退出原因分布赚钱或亏钱; "
            "MAE/MFE 说明止损止盈位置是否合理\n"
            "【执行质量】入场滑点 (entry_slippage, 单位基点) 是否在吃掉优势 (>10bps 要警告)\n"
            "【干预对照】如有人工干预 (interventions), 逐条点评是否必要\n"
            "【下周提醒】最多两条, 必须来自上面的数据\n"
            "禁止: 预测行情、建议改参数、任何收益承诺。样本小就直说样本小。500 字以内。"
        )
        text = ai._chat(prompt, max_tokens=1200)
        if not text:
            return None
    db.execute(
        "INSERT INTO journal_entries (day, kind, text, meta, created_at) "
        "VALUES (?, 'ai_weekly', ?, ?, ?)",
        (date.today().isoformat(), text,
         json.dumps({"period": data["period"], "trades": n_trades}, ensure_ascii=False),
         time.time()),
    )
    notify.alert(text, subject=f"swing2 周度复盘 ({data['period']})")
    log.info("weekly review generated: %d trades", n_trades)
    return text
