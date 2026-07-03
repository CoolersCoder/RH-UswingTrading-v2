"use client";

// 绿日日历: 月网格 + 连绿天数/绿日率 KPI —— 用户的核心指标页。

import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useApi } from "@/hooks/useApi";
import { DailyPnl, fmtUsd } from "@/lib/api";
import { Card, Empty, ErrorNote, PageHeader, StatTile } from "@/components/ui";

function monthKey(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export default function CalendarPage() {
  const { data, error } = useApi<{ daily: DailyPnl[] }>("/api/pnl/daily", 60_000);
  const [month, setMonth] = useState(() => new Date());

  const daily = useMemo(() => data?.daily ?? [], [data]);
  const byDay = useMemo(() => new Map(daily.map((d) => [d.day, d])), [daily]);

  const kpi = useMemo(() => {
    const active = daily.filter((d) => (d.exits_count ?? 0) > 0 || (d.realized_pnl ?? 0) !== 0);
    const green = daily.filter((d) => (d.realized_pnl ?? 0) > 0);
    let streak = 0;
    for (let i = daily.length - 1; i >= 0; i--) {
      const v = daily[i].realized_pnl ?? 0;
      if (v > 0) streak++;
      else if (v < 0) break;
      else break;
    }
    const total = daily.reduce((s, d) => s + (d.realized_pnl ?? 0), 0);
    return {
      streak,
      greenPct: daily.length ? (green.length / daily.length) * 100 : null,
      activeDays: active.length,
      total,
    };
  }, [daily]);

  const monthStats = useMemo(() => {
    const key = monthKey(month);
    const rows = daily.filter((d) => d.day.startsWith(key));
    const green = rows.filter((d) => (d.realized_pnl ?? 0) > 0).length;
    const red = rows.filter((d) => (d.realized_pnl ?? 0) < 0).length;
    const net = rows.reduce((s, d) => s + (d.realized_pnl ?? 0), 0);
    return { green, red, net, days: rows.length };
  }, [daily, month]);

  const cells = useMemo(() => {
    const y = month.getFullYear(), m = month.getMonth();
    const first = new Date(y, m, 1);
    const startPad = (first.getDay() + 6) % 7; // 周一开头
    const daysInMonth = new Date(y, m + 1, 0).getDate();
    const out: ({ day: string; date: number } | null)[] = Array(startPad).fill(null);
    for (let d = 1; d <= daysInMonth; d++) {
      out.push({ day: `${monthKey(month)}-${String(d).padStart(2, "0")}`, date: d });
    }
    return out;
  }, [month]);

  return (
    <>
      <PageHeader title="绿日日历" desc="绿 = 当日已实现盈亏 > 0（落袋为安的那种绿）" />

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="当前连绿" value={`${kpi.streak} 天`} tone={kpi.streak > 0 ? "up" : "neutral"} />
        <StatTile label="绿日率" value={kpi.greenPct != null ? `${kpi.greenPct.toFixed(1)}%` : "—"}
          sub="全部记录日" tone={(kpi.greenPct ?? 0) >= 55 ? "up" : "neutral"} />
        <StatTile label="有交易的天数" value={kpi.activeDays} />
        <StatTile label="累计已实现" value={`${kpi.total >= 0 ? "+" : ""}$${fmtUsd(kpi.total)}`}
          tone={kpi.total >= 0 ? "up" : "down"} />
      </div>

      <Card
        title={
          <span className="flex flex-wrap items-center gap-2.5">
            {`${month.getFullYear()} 年 ${month.getMonth() + 1} 月`}
            {monthStats.days > 0 && (
              <span className="num text-xs font-normal text-dim">
                绿 <span className="text-up">{monthStats.green}</span> · 红{" "}
                <span className="text-down">{monthStats.red}</span> · 净额{" "}
                <span className={monthStats.net >= 0 ? "text-up" : "text-down"}>
                  {monthStats.net >= 0 ? "+" : "−"}${fmtUsd(Math.abs(monthStats.net), 0)}
                </span>
              </span>
            )}
          </span>
        }
        action={
          <div className="flex gap-1">
            <button aria-label="上一月" className="focus-ring cursor-pointer rounded-md p-1.5 text-dim hover:bg-raised hover:text-ink"
              onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>
              <ChevronLeft size={16} />
            </button>
            <button aria-label="下一月" className="focus-ring cursor-pointer rounded-md p-1.5 text-dim hover:bg-raised hover:text-ink"
              onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>
              <ChevronRight size={16} />
            </button>
          </div>
        }
      >
        {error && <ErrorNote msg={error} />}
        {!error && daily.length === 0 && <Empty>还没有交易日数据 —— 纸面跑起来后这里会点亮。</Empty>}
        <div className="grid grid-cols-7 gap-1.5 text-center">
          {["一", "二", "三", "四", "五", "六", "日"].map((d) => (
            <div key={d} className="pb-1 text-xs text-faint">{d}</div>
          ))}
          {cells.map((c, i) => {
            if (!c) return <div key={`pad-${i}`} />;
            const rec = byDay.get(c.day);
            const pnl = rec?.realized_pnl ?? null;
            const cls = rec == null
              ? "border-line/40 text-faint"
              : pnl! > 0
                ? "border-up/40 bg-up/15 text-up"
                : pnl! < 0
                  ? "border-down/40 bg-down/15 text-down"
                  : "border-line bg-raised text-dim";
            return (
              <div key={c.day}
                title={rec ? `${c.day}: ${pnl! >= 0 ? "+" : ""}$${fmtUsd(pnl)}${rec.breaker_state ? " · 熔断" : ""}` : c.day}
                className={`num rounded-md border px-1 py-2 text-xs ${cls}`}>
                <div className="font-medium">{c.date}</div>
                {rec && <div className="mt-0.5 truncate text-[10px]">{pnl! >= 0 ? "+" : ""}{fmtUsd(pnl, 0)}</div>}
                {rec?.breaker_state && (
                  <div className="mt-0.5 rounded bg-warn/20 text-[9px] font-medium text-warn">熔断</div>
                )}
              </div>
            );
          })}
        </div>
      </Card>
    </>
  );
}
