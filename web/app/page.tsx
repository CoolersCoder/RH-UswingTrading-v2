"use client";

// 今日作战板 — 职业盯盘动线: ① 红绿灯(能不能做) → ② 账户(亏赚多少) →
// ③ 今日叙事(要做什么) → ④ 候选动作。零经验用户 10 秒读完全局。

import { useApi } from "@/hooks/useApi";
import { api, fmtUsd, Plan, Regime, SETUP_NAMES } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader, PnLValue, Skeleton, StatTile } from "@/components/ui";
import HeroRegime from "@/components/HeroRegime";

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
  realized_today: number;
}

interface RiskLite {
  breaker_today: string;
  config: { trade_mode: string };
  account: { equity?: string; last_equity?: string } | null;
  worst_case?: { total_stop_loss: number; positions: number };
}

interface TierRow {
  id: number | null; symbol: string; setup: string; score: number | null; signal_close: number;
  stop_init: number; target1: number; target2: number; sector: string | null; status: string;
  block_reason?: string | null; reasons: string[]; atr_pct: number | null; tier: number;
}
interface WatchRow {
  symbol: string; name?: string; industry?: string; close?: number; atr_pct?: number | null;
  avgvol20_m?: number | null; rev_growth?: number | null; summary?: string | null; veto: boolean;
  veto_reason?: string | null; catalyst?: string | null; chg_1d?: number | null;
  drop_cause?: string | null; cause_evidence?: string | null;
}
const CAUSE_ZH: Record<string, string> = {
  market: "大盘", sector: "板块", noise: "噪音", fundamental: "基本面",
};
interface TiersResp {
  day: string; preview: boolean; max_new: number; tier1: TierRow[]; tier2: TierRow[]; tier3: WatchRow[];
  watchlist_day?: string;
}
type EarnBy = Record<string, { next_date: string; days_to: number;
  stats: { avg_abs_gap_pct?: number; worst_day_pct?: number } }>;

function TierCard({ tier, title, desc, rows, earnBy, onChange }: {
  tier: 1 | 2; title: string; desc: string; rows: TierRow[]; earnBy: EarnBy; onChange: () => Promise<void>;
}) {
  return (
    <Card title={title} className="mb-4">
      <p className="mb-3 text-xs leading-relaxed text-faint">{desc}</p>
      {rows.length === 0 && (
        <Empty>{tier === 1 ? "今天没有必买 —— 不凑单也是纪律。" : "没有排在上限之后的合格候选。"}</Empty>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        {rows.map((p) => {
          const st = p.status === "preview" ? { label: "预览", tone: "neutral" as const } : (STATUS[p.status] ?? STATUS.proposed);
          const risk = p.signal_close && p.stop_init ? p.signal_close - p.stop_init : null;
          return (
            <article key={p.symbol}
              className={`rounded-lg border p-4 transition-colors duration-150 ${tier === 1
                ? "border-up/40 bg-up/5 hover:bg-up/10" : "border-line bg-raised/40 hover:bg-raised/60"}`}>
              <header className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <span className="num text-lg font-semibold">{p.symbol}</span>
                  <Badge tone={tier === 1 ? "up" : "warn"}>{tier === 1 ? "必买" : "可选"}</Badge>
                  <Badge tone="primary">{SETUP_NAMES[p.setup] ?? p.setup}</Badge>
                  <Badge tone={st.tone}>{st.label}</Badge>
                </div>
                <span className="num text-xs text-faint">评分 {p.score?.toFixed(0) ?? "—"}</span>
              </header>
              <dl className="num mt-3 grid grid-cols-5 gap-2 text-center text-xs">
                <div><dt className="text-faint">参考价</dt><dd className="mt-0.5 text-sm text-ink">{fmtUsd(p.signal_close)}</dd></div>
                <div><dt className="text-faint">止损</dt><dd className="mt-0.5 text-sm text-down">{fmtUsd(p.stop_init)}</dd></div>
                <div><dt className="text-faint">T1 (½仓)</dt><dd className="mt-0.5 text-sm text-up">{fmtUsd(p.target1)}</dd></div>
                <div><dt className="text-faint">T2</dt><dd className="mt-0.5 text-sm text-up">{fmtUsd(p.target2)}</dd></div>
                <div><dt className="text-faint">ATR%</dt><dd className="mt-0.5 text-sm text-ink">{p.atr_pct != null ? (p.atr_pct * 100).toFixed(1) : "—"}</dd></div>
              </dl>
              {p.reasons?.[0] && <p className="mt-2 text-xs text-dim">{p.reasons[0]}</p>}
              {earnBy[p.symbol] && (
                <div className="mt-3 rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
                  财报 {earnBy[p.symbol].next_date} ({earnBy[p.symbol].days_to} 天后) · 过往平均跳空
                  ±{earnBy[p.symbol].stats.avg_abs_gap_pct ?? "—"}%, 最差当日 {earnBy[p.symbol].stats.worst_day_pct ?? "—"}%
                </div>
              )}
              <footer className="mt-3 flex items-center justify-between">
                <span className="text-xs text-faint">
                  {p.sector ?? "—"}{risk ? ` · 每股风险 ${risk.toFixed(2)}` : ""}
                  {p.block_reason ? ` · ${p.block_reason}` : ""}
                </span>
                {p.id != null && p.status === "proposed" && (
                  <div className="flex gap-2">
                    <Button variant="ghost"
                      onClick={async () => { await api.post(`/api/plan/${p.id}/skip`); await onChange(); }}>
                      跳过
                    </Button>
                    <Button variant="primary"
                      onClick={async () => { await api.post(`/api/plan/${p.id}/approve`); await onChange(); }}>
                      {tier === 2 ? "买入" : "批准"}
                    </Button>
                  </div>
                )}
                {p.id != null && tier === 1 && p.status === "approved" && (
                  <Button variant="ghost"
                    onClick={async () => { await api.post(`/api/plan/${p.id}/skip`); await onChange(); }}>
                    跳过这只
                  </Button>
                )}
              </footer>
            </article>
          );
        })}
      </div>
    </Card>
  );
}

export default function TodayPage() {
  const regime = useApi<Regime>("/api/regime", 60_000);
  const today = useApi<{ day: string; plans: Plan[] }>("/api/plan/today", 30_000);
  const riskInfo = useApi<RiskLite>("/api/risk", 60_000);
  const status = useApi<TodayStatus>("/api/status/today", 30_000);
  const earn = useApi<{ items: { symbol: string; next_date: string; days_to: number;
    stats: { avg_abs_gap_pct?: number; worst_day_pct?: number } }[] }>("/api/earnings/upcoming", 5 * 60_000);
  const earnBy = Object.fromEntries((earn.data?.items ?? []).map((b) => [b.symbol, b]));

  const tiers = useApi<TiersResp>("/api/tiers", 60_000);
  const t1 = tiers.data?.tier1 ?? [];
  const t2 = tiers.data?.tier2 ?? [];
  const t3 = tiers.data?.tier3 ?? [];
  const refreshAll = async () => { await Promise.all([today.refresh(), tiers.refresh()]); };
  const plans = today.data?.plans ?? [];
  const proposed = t1.filter((p) => p.status === "proposed");
  const breaker = riskInfo.data?.breaker_today;
  const mode = riskInfo.data?.config?.trade_mode;

  const equity = riskInfo.data?.account?.equity ? Number(riskInfo.data.account.equity) : null;
  const lastEquity = riskInfo.data?.account?.last_equity ? Number(riskInfo.data.account.last_equity) : null;
  const dayChange = equity != null && lastEquity != null && lastEquity > 0 ? equity - lastEquity : null;
  const dayChangePct = dayChange != null && lastEquity ? (dayChange / lastEquity) * 100 : null;

  return (
    <>
      <PageHeader
        title="今日作战板"
        desc={
          today.data
            ? `${today.data.day} · ${mode === "auto" ? "全自动 (纸面)" : "半自动 (需批准)"}` +
              (status.updatedAt ? ` · 数据 ${status.updatedAt.toLocaleTimeString("zh-CN", { hour12: false })} 自动更新` : "")
            : undefined
        }
        action={
          <div className="flex gap-2">
            <Button onClick={async () => { await api.post("/api/plan/generate"); await refreshAll(); }}
              busyLabel="扫描中">重新扫描</Button>
            {proposed.length > 0 && (
              <Button variant="primary"
                onClick={async () => { await api.post("/api/plan/approve-all"); await refreshAll(); }}>
                批准第一级
              </Button>
            )}
            <Button variant="primary"
              onClick={async () => { await api.post("/api/execute"); await refreshAll(); }}
              busyLabel="下单中">执行入场</Button>
          </div>
        }
      />

      {/* ① 红绿灯 */}
      <HeroRegime regime={regime.data} />

      {/* ② 账户三大数字 */}
      <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <StatTile label="账户净值"
          value={equity != null ? `$${fmtUsd(equity, 0)}` : "—"}
          sub="纸面账户" />
        <div className="card p-4">
          <div className="text-xs text-dim">今日变化 (含浮动)</div>
          <div className="mt-1.5 text-xl leading-tight">
            <PnLValue value={dayChange} pct={dayChangePct} digits={0} />
          </div>
          <div className="mt-1 text-xs text-faint">相对昨日收盘净值</div>
        </div>
        <StatTile label="持仓"
          value={status.data != null ? `${status.data.open_positions} 笔` : "—"}
          sub={riskInfo.data?.worst_case && riskInfo.data.worst_case.positions > 0
            ? `最坏情况 −$${fmtUsd(riskInfo.data.worst_case.total_stop_loss, 0)}（全部止损）`
            : "空仓 = 零风险敞口"} />
      </div>

      {/* ③ 今日叙事 */}
      {status.loading && <Card className="mb-4"><Skeleton rows={2} /></Card>}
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

      {/* ④ 三级候选: 必买 / 可买可不买 / 观察 */}
      {tiers.error && <ErrorNote msg={tiers.error} />}
      {tiers.loading && <Card className="mb-4"><Skeleton rows={4} /></Card>}
      {tiers.data && (
        <>
          {tiers.data.preview && (
            <p className="mb-3 rounded-md border border-line bg-raised/40 px-3 py-2 text-xs text-dim">
              预览 —— 今天还没生成正式计划, 下面是按当前规则用最近收盘数据算出的结果;
              交易日 08:30 盘前正式生成, 09:35 执行第一级。
            </p>
          )}
          <TierCard tier={1} title={`第一级 · 必买 (${t1.length})`}
            desc={mode === "auto"
              ? `09:35 自动下单 · 每日最多新开 ${tiers.data.max_new} 只 · 开盘高于参考价 2% 不追、SPY 低开 1% 当日不买、风控闸照走`
              : "半自动模式: 需要批准后执行"}
            rows={t1} earnBy={earnBy} onChange={refreshAll} />
          <TierCard tier={2} title={`第二级 · 可买可不买 (${t2.length})`}
            desc={`同样通过全部规则, 只是排在每日 ${tiers.data.max_new} 只上限之后。不会自动下单, 你批准哪只就买哪只;
              当天新开数已满时风控会拦截, 需要先跳过一只第一级。`}
            rows={t2} earnBy={earnBy} onChange={refreshAll} />
          <Card title={`第三级 · 观察 (${t3.length})`}
            action={<a href="/market" className="text-xs text-primary hover:underline">详细研判 → 市场雷达</a>}>
            <p className="mb-3 text-xs text-faint">
              高波动 + 日均 ≥1000 万股 + 基本面过关 (或有已确定催化) 的票, 但今天没有买入形态 —— 只看不买, 等它出形态。
              {tiers.data.watchlist_day ? ` 名单信号日 ${tiers.data.watchlist_day}。` : ""}
            </p>
            {t3.length === 0 && <Empty>观察名单还没生成 (盘前 08:30 自动生成)</Empty>}
            <div className="divide-y divide-line">
              {t3.map((w) => (
                <div key={w.symbol} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2">
                  <span className="num w-14 font-semibold text-ink">{w.symbol}</span>
                  <span className="num w-20 text-xs text-dim">${w.close?.toFixed(2) ?? "—"}
                    {w.chg_1d != null && (
                      <span className={w.chg_1d >= 0 ? " text-up" : " text-down"}> {(w.chg_1d * 100).toFixed(1)}%</span>
                    )}
                  </span>
                  <span className="num w-32 text-xs text-faint">
                    ATR {w.atr_pct != null ? (w.atr_pct * 100).toFixed(1) : "—"}% · {w.avgvol20_m?.toFixed(0) ?? "—"}M 股
                  </span>
                  {w.veto && <Badge tone="down">剔除: {w.veto_reason}</Badge>}
                  {w.catalyst && <Badge tone="up">潜力: {w.catalyst}</Badge>}
                  {w.drop_cause && w.drop_cause !== "none" && (
                    <Badge tone={w.drop_cause === "fundamental" ? "down" : "warn"}>
                      主因: {CAUSE_ZH[w.drop_cause] ?? w.drop_cause}
                    </Badge>
                  )}
                  <span className="min-w-0 flex-1 text-xs text-dim">{w.summary ?? w.industry ?? ""}</span>
                </div>
              ))}
            </div>
          </Card>
        </>
      )}
    </>
  );
}
