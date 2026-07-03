"use client";

// 权益曲线 + 晋级记分卡 (实盘讨论的硬前提)。

import { useApi } from "@/hooks/useApi";
import { fmtUsd } from "@/lib/api";
import { Badge, Card, Empty, ErrorNote, PageHeader, Skeleton } from "@/components/ui";
import LineChart from "@/components/LineChart";

interface Criterion { value: number | null; target: number; pass: boolean }

const CRITERIA_LABELS: Record<string, string> = {
  trading_days: "前向交易日 ≥20",
  closed_trades: "平仓笔数 ≥30",
  win_rate_pct: "胜率 ≥55%",
  profit_factor: "盈利因子 ≥1.3",
  cash_in_day_pct: "绿日率 ≥60%",
  max_drawdown_pct: "最大回撤 ≤6%",
};

export default function EquityPage() {
  const curve = useApi<{ curve: { date: string; equity: number }[] }>("/api/pnl/equity-curve", 60_000);
  const score = useApi<{ criteria: Record<string, Criterion>; all_pass: boolean; note: string }>(
    "/api/pnl/scorecard", 60_000);

  return (
    <>
      <PageHeader title="权益曲线" desc="纸面账户逐日权益 (EOD 记录)" />

      <Card className="mb-4">
        {curve.loading && <Skeleton rows={5} />}
        {curve.error && <ErrorNote msg={curve.error} />}
        {curve.data && curve.data.curve.length === 0 && (
          <Empty>还没有权益记录 —— 每个交易日 16:15 EOD 对账后写入。</Empty>
        )}
        {curve.data && curve.data.curve.length > 0 && (
          <LineChart
            points={curve.data.curve.map((p) => ({ date: p.date, value: p.equity }))}
            formatValue={(v) => `$${fmtUsd(v, 0)}`}
          />
        )}
      </Card>

      <Card title="实盘晋级记分卡"
        action={score.data && (
          <Badge tone={score.data.all_pass ? "up" : "warn"}>
            {score.data.all_pass ? "全部达标" : "尚未达标"}
          </Badge>
        )}>
        {score.error && <ErrorNote msg={score.error} />}
        {score.data && (
          <>
            <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {Object.entries(score.data.criteria).map(([key, c]) => (
                <li key={key}
                  className={`flex items-center justify-between rounded-lg border px-3.5 py-2.5 text-sm ${
                    c.pass ? "border-up/30 bg-up/10" : "border-line bg-raised/40"
                  }`}>
                  <span className="text-dim">{CRITERIA_LABELS[key] ?? key}</span>
                  <span className={`num font-semibold ${c.pass ? "text-up" : "text-ink"}`}>
                    {c.value ?? "—"}
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs text-faint">{score.data.note}</p>
          </>
        )}
      </Card>
    </>
  );
}
