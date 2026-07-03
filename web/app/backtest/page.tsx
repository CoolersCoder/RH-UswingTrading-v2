"use client";

// 回测: 运行表单 + 结果指标 + Phase 1 walk-forward 网格的诚实结论。

import { useState } from "react";
import { useApi } from "@/hooks/useApi";
import { api, fmtPct } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader, StatTile } from "@/components/ui";

interface BtResult {
  trades: number;
  win_rate_pct: number | null;
  expectancy_r: number | null;
  profit_factor: number | null;
  cagr_pct: number;
  max_drawdown_pct: number;
  green_day_pct_plan: number | null;
  cash_in_day_pct: number | null;
  exit_reasons: Record<string, number>;
  monte_carlo: { risk_of_ruin_pct?: number };
  days: number;
}

interface GridRow {
  [k: string]: string | number | boolean | null;
}

export default function BacktestPage() {
  const wf = useApi<{ grid3: GridRow[] | null; grid2: GridRow[] | null }>("/api/backtest/walkforward");
  const [form, setForm] = useState({ start: "2022-01-01", end: "2026-07-01", t1_r: 0.75, t2_r: 2.0, time_stop_days: 5, cost_bps: 3 });
  const [result, setResult] = useState<BtResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const run = async () => {
    setErr(null);
    try {
      setResult(await api.post<BtResult>("/api/backtest/run", form));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const num = (v: string) => Number(v) || 0;
  const field = (label: string, key: keyof typeof form, step = "0.05") => (
    <label className="flex flex-col gap-1 text-xs text-dim">
      {label}
      <input
        type={key === "start" || key === "end" ? "date" : "number"}
        step={step}
        value={String(form[key])}
        onChange={(e) => setForm({ ...form, [key]: key === "start" || key === "end" ? e.target.value : num(e.target.value) })}
        className="focus-ring num min-h-[38px] rounded-lg border border-line bg-raised px-3 text-sm text-ink"
      />
    </label>
  );

  return (
    <>
      <PageHeader title="回测" desc="同一套代码跑历史 —— 参数与 git hash 入库, 同参重跑必须可复现" />

      <Card title="运行一次回测" className="mb-4"
        action={<Button variant="primary" onClick={run} busyLabel="回测中">运行</Button>}>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {field("开始", "start")}
          {field("结束", "end")}
          {field("T1 (R)", "t1_r")}
          {field("T2 (R)", "t2_r")}
          {field("时停 (天)", "time_stop_days", "1")}
          {field("成本 (bps/边)", "cost_bps", "1")}
        </div>
        {err && <div className="mt-3"><ErrorNote msg={err} /></div>}
      </Card>

      {result && (
        <div className="mb-4">
          <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile label="期望 (R/笔)" value={result.expectancy_r ?? "—"}
              tone={(result.expectancy_r ?? 0) > 0 ? "up" : "down"} sub={`${result.trades} 笔 · ${result.days} 交易日`} />
            <StatTile label="盈利因子" value={result.profit_factor ?? "—"}
              tone={(result.profit_factor ?? 0) >= 1.3 ? "up" : "neutral"} sub={`胜率 ${fmtPct(result.win_rate_pct)}`} />
            <StatTile label="CAGR / 最大回撤" value={`${fmtPct(result.cagr_pct)} / ${fmtPct(result.max_drawdown_pct)}`}
              tone={result.cagr_pct > 0 ? "up" : "down"} />
            <StatTile label="绿日率 (计划口径)" value={fmtPct(result.green_day_pct_plan)}
              sub={`落袋日占比 ${fmtPct(result.cash_in_day_pct)} · MC破产率 ${fmtPct(result.monte_carlo?.risk_of_ruin_pct)}`} />
          </div>
          <Card title="退出原因分布">
            <div className="flex flex-wrap gap-2">
              {Object.entries(result.exit_reasons).map(([k, v]) => (
                <Badge key={k} tone="neutral">{k}: {v}</Badge>
              ))}
            </div>
          </Card>
        </div>
      )}

      <Card title="Phase 1 walk-forward 结论 (诚实记录)">
        <div className="mb-3 rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm text-warn">
          五窗 walk-forward × 78 组参数, 没有配置通过晋级闸门 (期望&gt;0.05R + PF≥1.3 + 绿日≥55% + 回撤≤10%)。
          零成本毛期望 +0.039R / PF 1.13 —— 信号有微弱优势但极薄, 结论以 4 周纸面前向测试为准。
        </div>
        {wf.data?.grid3 && (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[700px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-faint">
                  {["形态组合", "T1", "T2", "时停", "期望R", "PF", "绿日%", "回撤%", "笔数"].map((h) => (
                    <th key={h} className="pb-2 pr-3 font-medium">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="num">
                {(wf.data.grid3 as GridRow[]).map((r, i) => (
                  <tr key={i} className="border-b border-line/40">
                    <td className="py-1.5 pr-3">{String(r.setups)}</td>
                    <td className="py-1.5 pr-3">{String(r.t1)}</td>
                    <td className="py-1.5 pr-3">{String(r.t2)}</td>
                    <td className="py-1.5 pr-3">{String(r.time_stop)}</td>
                    <td className={`py-1.5 pr-3 ${Number(r.expectancy_r) > 0 ? "text-up" : "text-down"}`}>
                      {String(r.expectancy_r)}
                    </td>
                    <td className="py-1.5 pr-3">{String(r.profit_factor)}</td>
                    <td className="py-1.5 pr-3">{String(r.green_day_pct_plan)}</td>
                    <td className="py-1.5 pr-3">{String(r.max_drawdown_pct)}</td>
                    <td className="py-1.5">{String(r.trades)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!wf.data?.grid3 && <Empty>网格结果未加载 (先跑 scripts/run_backtest.py grid3)</Empty>}
      </Card>
    </>
  );
}
