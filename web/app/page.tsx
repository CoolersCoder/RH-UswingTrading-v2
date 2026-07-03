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

interface TodayStatus {
  narrative: string;
  needs_action: string[];
  open_positions: number;
}

export default function TodayPage() {
  const regime = useApi<Regime>("/api/regime", 60_000);
  const today = useApi<{ day: string; plans: Plan[] }>("/api/plan/today", 30_000);
  const riskInfo = useApi<{ breaker_today: string; config: { trade_mode: string } }>("/api/risk", 60_000);
  const status = useApi<TodayStatus>("/api/status/today", 30_000);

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

      {status.data && (
        <section className="mb-4 rounded-xl border border-primary/25 bg-primary/10 px-4 py-3.5">
          <p className="text-sm leading-relaxed text-ink">{status.data.narrative}</p>
          {status.data.needs_action.length > 0 && (
            <ul className="mt-2 space-y-1">
              {status.data.needs_action.map((a) => (
                <li key={a} className="text-sm font-medium text-warn">→ {a}</li>
              ))}
            </ul>
          )}
        </section>
      )}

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
          regime.data?.state === "risk_off" ? (
            <div className="rounded-lg border border-line bg-raised/40 px-5 py-8 text-center">
              <p className="text-base font-semibold text-ink">现在, 空仓就是最优仓位</p>
              <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-dim">
                SPY 在 200 日均线下方。历史数据里这种环境做多胜率显著变差,
                系统选择不出手 —— 这是一个主动决策, 不是故障。等待跟随突破日确认后自动恢复。
              </p>
            </div>
          ) : (
            <Empty>今日无形态命中 —— 不凑单也是纪律。明天盘前 08:30 会再扫一遍。</Empty>
          )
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
