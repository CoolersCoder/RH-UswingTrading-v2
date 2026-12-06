"""SEC EDGAR 近期公告 (免费, 官方) —— 给新闻研判提供「已正式披露」的硬事实。

EDGAR 要求 User-Agent 自报身份; 这里只用通用客户端名, 不带任何个人信息。
失败一律返回 [] (fail-open, 只影响研判输入)。ticker→CIK 映射缓存 7 天, 每只公告列表缓存 6 小时。
"""

from __future__ import annotations

import logging
import time

import requests

from ..core import db

log = logging.getLogger("swing2.filings")

_UA = {"User-Agent": "swing2-research/1.0 (personal research tool)"}

# 8-K 条目号 → 含义 (只列研判有用的)
ITEM_8K = {
    "1.01": "签订重大协议", "1.02": "终止重大协议", "1.03": "破产/接管", "2.01": "完成收购/出售资产",
    "2.02": "业绩公告", "2.03": "新增重大债务", "2.04": "债务加速/违约触发", "2.05": "裁员/重组费用",
    "2.06": "资产减值", "3.01": "退市/不符合上市标准通知", "3.02": "未注册股票发行", "4.01": "更换审计师",
    "4.02": "财报不可依赖 (重述)", "5.01": "控制权变更", "5.02": "高管/董事变动", "7.01": "Reg FD 披露",
    "8.01": "其他事件",
}
FORMS = {
    "8-K": "重大事件公告", "NT 10-Q": "季报逾期通知", "NT 10-K": "年报逾期通知", "10-Q": "季报",
    "10-K": "年报", "S-1": "发行注册", "S-3": "储架发行注册", "424B5": "增发招股书", "424B3": "发行招股书",
    "SC 13D": "大股东 (≥5%, 主动) 持股披露", "SC 13D/A": "大股东持股变更", "4": "内部人交易",
    "DEF 14A": "股东大会委托书",
}


def _cik(sym: str) -> str | None:
    m = db.get_kv("sec_tickers")
    if not m or time.time() - m.get("ts", 0) > 7 * 86400:
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=_UA, timeout=20)
        r.raise_for_status()
        m = {"ts": time.time(), "map": {v["ticker"].upper(): str(v["cik_str"]).zfill(10)
                                         for v in r.json().values()}}
        db.set_kv("sec_tickers", m)
    return m["map"].get(sym.upper())


def recent(sym: str, days: int = 10) -> list[dict]:
    """近 days 天的公告: [{form, date, desc}], 新→旧, 内部人交易 (Form 4) 合并成一条计数。"""
    key = f"sec-recent-{sym.upper()}-{days}"
    c = db.get_kv(key)
    if c and time.time() - c.get("ts", 0) < 6 * 3600:
        return c["rows"]
    try:
        cik = _cik(sym)
        if not cik:
            return []
        r = requests.get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=_UA, timeout=20)
        r.raise_for_status()
        rec = r.json()["filings"]["recent"]
    except Exception as exc:  # noqa: BLE001
        log.warning("sec filings %s failed: %s", sym, exc)
        return []
    cutoff = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    rows, n4 = [], 0
    items_col = rec.get("items") or [""] * len(rec["form"])
    for form, date, items in zip(rec["form"], rec["filingDate"], items_col):
        if date < cutoff:
            break
        if form == "4":
            n4 += 1
            continue
        if form not in FORMS:
            continue
        desc = FORMS[form]
        if form == "8-K" and items:
            desc += ": " + "、".join(ITEM_8K.get(i.strip(), i.strip()) for i in items.split(",")
                                    if i.strip() and i.strip() != "9.01")
        rows.append({"form": form, "date": date, "desc": desc})
    if n4:
        rows.append({"form": "4", "date": cutoff + "起", "desc": f"内部人交易申报 {n4} 份 (方向需看明细)"})
    db.set_kv(key, {"rows": rows, "ts": time.time()})
    return rows
