"""宏观事件日历 —— FOMC 决议日 / CPI 发布日是「全市场的财报日」。

规则 (MACRO_EVENT_VETO): 事件日不开新仓 ——
- FOMC 决议 14:00 ET 公布, 09:35 入场几小时后就迎来二元事件, 时机极差;
- CPI 8:30 ET 发布, 当日上午的鞭打式波动会把刚进场的仓位直接甩到止损。
存量持仓不动 (止损单就是保护), 只挡新入场 —— 全年约挡 ~20 个交易日。

日期来源 (2026、2027 已核对官方日程, 每年 12 月需更新下一年):
- FOMC: federalreserve.gov/monetarypolicy/fomccalendars.htm (取会议第二天=决议日)
- CPI:  bls.gov/schedule/news_release/cpi.htm
日历用尽时 (今天已超过最后一条) 每日告警提醒更新, fail-open 不挡交易。
"""

from __future__ import annotations

import logging

from .. import config
from ..core import db

log = logging.getLogger("swing2.macro")

# {日期: 事件名}
EVENTS: dict[str, str] = {
    # 2026 H2 (系统 2026-07 上线, 上半年省略)
    "2026-07-14": "CPI",
    "2026-07-29": "FOMC",
    "2026-08-12": "CPI",
    "2026-09-11": "CPI",
    "2026-09-16": "FOMC",
    "2026-10-14": "CPI",
    "2026-10-28": "FOMC",
    "2026-11-10": "CPI",
    "2026-12-09": "FOMC",
    "2026-12-10": "CPI",
    # 2027 —— 2026-12-05 逐条核对官网:
    #   FOMC: federalreserve.gov fomccalendars.htm (页面 Last Update 2026-11-18; 2026-11-12 修订版,
    #         原 12/7-8 会议挪到 11/16-17, 全年 8 次)。日期在前一次会议确认前均为暂定。
    #   CPI:  bls.gov/schedule/news_release/cpi.htm, 均为 08:30 ET。
    "2027-01-13": "CPI",
    "2027-01-27": "FOMC",
    "2027-02-11": "CPI",
    "2027-03-10": "CPI",
    "2027-03-17": "FOMC",
    "2027-04-13": "CPI",
    "2027-04-28": "FOMC",
    "2027-05-12": "CPI",
    "2027-06-09": "FOMC",
    "2027-06-10": "CPI",
    "2027-07-14": "CPI",
    "2027-07-28": "FOMC",
    "2027-08-11": "CPI",
    "2027-09-14": "CPI",
    "2027-09-15": "FOMC",
    "2027-10-14": "CPI",
    # 官网标注 "Monetary Policy Strategy Meeting"; 媒体报道称这次只讨论中长期策略、不做利率决议。
    # 仍按事件日挡新仓 (多挡一天代价很小, 万一有声明/讲话就是二元事件)。
    "2027-10-27": "FOMC",  # 策略会
    "2027-11-10": "CPI",
    "2027-11-17": "FOMC",
    "2027-12-10": "CPI",
    # 2028 首次会议 1/25-26 (官网脚注), 2028 CPI 日程待 BLS 公布后补
}

_EXHAUST_ALERTED_KV = "macro_calendar_exhaust_alerted"


def event_on(day: str) -> str | None:
    """当日的宏观事件名, 没有则 None。"""
    return EVENTS.get(day)


def entry_blocked(day: str) -> str | None:
    """当日禁止新入场的原因 (事件名), 不禁则 None。"""
    if not config.MACRO_EVENT_VETO:
        return None
    return event_on(day)


def alert_if_exhausted(day: str) -> None:
    """日历用尽 → 告警一次/年 (fail-open: 不挡交易, 但必须有人去更新日期)。"""
    last = max(EVENTS) if EVENTS else ""
    if day > last and db.get_kv(_EXHAUST_ALERTED_KV) != last:
        from ..services import notify

        notify.alert(f"宏观事件日历最后一条是 {last}, 已用尽 — 请从 Fed/BLS 官网更新下一年日期 "
                     f"(backend/app/data/macro_calendar.py)。", subject="swing2 宏观日历需更新")
        db.set_kv(_EXHAUST_ALERTED_KV, last)
