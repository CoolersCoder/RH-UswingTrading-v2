"use client";

// 今日看板: 大盘状态 → 候选计划卡片 → 批准/执行。

import { useApi } from "@/hooks/useApi";
import { api, fmtUsd, Plan, Regime, SETUP_NAMES } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader } from "@/components/ui";
import RegimeBadge from "@/components/RegimeBadge";

const STATUS: Record<string, { label: string; tone: "neutral" | "up" | "down" | "warn" | "primary" }> = {
  proposed: { label: "待批准", tone: "warn" },
  approved: { label: "已批准", tone: "primary" },
  executed: { label: "已执行", tone: "up" },
  skipped: { label: "已跳过", tone: "neutral" },
  expired: { label: "已过期", tone: "neutral" },
  blocked: { label: "被风控拦截", tone: "down" },
};

export default function TodayPage() {
  const regime = useApi<Regime>("/api/regime", 60_000);
  const today = useApi<{ day: string; plans: Plan[] }>("/api/plan/today", 30_000);
  const riskInfo = useApi<{ breaker_today: string; config: { trade_mode: string } }>("/api/risk", 60_000);

  const plans = today.data?.plans ?? [];
  const proposed = plans.filter((p) => p.status === "proposed");
  const breaker = riskInfo.data?.breaker_today;
  const mode = riskInfo.data?.config?.trade_mode;

  return (
    <>
      <PageHeader
        title="今日作战板"
        desc={today.data ? `${today.data.day} · ${mode === "auto" ? "全自动 (纸面)" : "半自动 (需批准)"}` : undefined}
        action={
          <div className="flex gap-2">
            <Button onClick={async () => { await api.post("/api/plan/generate"); await today.refresh(); }}
              busyLabel="扫描中">重新扫描</Button>
            {proposed.length > 0 && (
              <Button variant="primary"
                onClick={async () => { await api.post("/api/plan/approve-all"); await today.refresh(); }}>
                全部批准 ({proposed.length})
              </Button>
            )}
            <Button variant="primary"
              onClick={async () => { await api.post("/api/execute"); await today.refresh(); }}
              busyLabel="下单中">执行入场</Button>
          </div>
        }
      />

      {breaker && breaker !== "none" && (
        <div role="alert" className="mb-4 rounded-lg border border-down/40 bg-down/10 px-4 py-3 text-sm text-down">
          当日{breaker === "hard" ? "硬" : "软"}熔断已触发 —— 今日禁止新入场，存量止损照常有效。
        </div>
      )}

      <Card title="大盘状态门" className="mb-4">
        <RegimeBadge regime={regime.data} />
        {regime.data?.detail?.note && (
          <p className="mt-2 text-sm text-dim">{regime.data.detail.note}</p>
        )}
      </Card>

      <Card title={`今日候选 (${plans.length})`}>
        {today.error && <ErrorNote msg={today.error} />}
        {!today.error && plans.length === 0 && (
          <Empty>今日暂无候选 —— 大盘门禁或无形态命中。这不是故障：没有信号就不交易。</Empty>
        )}
        <div className="grid gap-3 lg:grid-cols-2">
          {plans.map((p) => {
            const st = STATUS[p.status] ?? STATUS.proposed;
            const risk = p.signal_close && p.stop_init ? p.signal_close - p.stop_init : null;
            return (
              <article key={p.id} className="rounded-lg border border-line bg-raised/40 p-4">
                <header className="flex items-center justify-between">
                  <div className="flex items-center gap-2.5">
                    <span className="num text-base font-semibold">{p.symbol}</span>
                    <Badge tone="primary">{SETUP_NAMES[p.setup] ?? p.setup}</Badge>
                    <Badge tone={st.tone}>{st.label}</Badge>
                  </div>
                  <span className="num text-xs text-faint">评分 {p.score?.toFixed(0) ?? "—"}</span>
                </header>
                <dl className="num mt-3 grid grid-cols-4 gap-2 text-center text-xs">
                  <div><dt className="text-faint">参考价</dt><dd className="mt-0.5 text-ink">{fmtUsd(p.signal_close)}</dd></div>
                  <div><dt className="text-faint">止损</dt><dd className="mt-0.5 text-down">{fmtUsd(p.stop_init)}</dd></div>
                  <div><dt className="text-faint">T1 (½仓)</dt><dd className="mt-0.5 text-up">{fmtUsd(p.target1)}</dd></div>
                  <div><dt className="text-faint">T2</dt><dd className="mt-0.5 text-up">{fmtUsd(p.target2)}</dd></div>
                </dl>
                <footer className="mt-3 flex items-center justify-between">
                  <span className="text-xs text-faint">
                    {p.sector ?? "—"}{risk ? ` · 每股风险 $${risk.toFixed(2)}` : ""}
                    {p.block_reason ? ` · ${p.block_reason}` : ""}
                  </span>
                  {p.status === "proposed" && (
                    <div className="flex gap-2">
                      <Button variant="ghost"
                        onClick={async () => { await api.post(`/api/plan/${p.id}/skip`); await today.refresh(); }}>
                        跳过
                      </Button>
                      <Button variant="primary"
                        onClick={async () => { await api.post(`/api/plan/${p.id}/approve`); await today.refresh(); }}>
                        批准
                      </Button>
                    </div>
                  )}
                </footer>
              </article>
            );
          })}
        </div>
      </Card>
    </>
  );
}
