"use client";

// 市场雷达 — ① 情绪 (CNN 恐惧贪婪 + 7 分项 + VIX 期限) → ② 板块 (AI 雷达 + 主题 ETF 强弱)
// → ③ 高流动高波动观察名单 (本地 LLM 新闻研判)。全部是观察/参考, 不下单、不进交易规则。

import { useState } from "react";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader, Skeleton, StatTile } from "@/components/ui";
import LineChart from "@/components/LineChart";

interface Component { name: string; desc: string; score: number | null; label: string }
interface SentimentResp {
  latest: {
    score: number | null; label: string; timestamp?: string; stale?: boolean; error?: string;
    previous?: { close?: number; week?: number; month?: number; year?: number };
    components: Record<string, Component>;
  };
  history: { day: string; score: number }[];
  vix: { vix: number; vix3m: number; ratio: number | null; date: string } | null;
}
interface Judgment {
  event_type?: string; materiality?: number; sentiment?: number; theme?: string;
  summary_zh?: string; risk_flags?: string[]; upcoming_binary_event?: string | null;
  drop_cause?: string | null; cause_evidence?: string | null;
}
interface Fund {
  name?: string; industry?: string; rev_growth?: number | null; gross_margin?: number | null;
  op_cashflow?: number | null; dilution_yoy?: number | null; net_upgrades_90d?: number;
  upgrades_90d?: number; downgrades_90d?: number; rec_mean?: number | null; target_mean?: number | null;
}
interface WatchItem {
  rank: number; symbol: string; sector: string; score: number; close: number;
  features?: { atr_pct?: number | null; range5_pct?: number | null; chg_1d?: number | null;
    fundamentals?: Fund };
  judgment: Judgment | null; veto: boolean; veto_reason: string | null; headlines: string[];
}
interface WatchResp {
  day?: string; signal_date?: string; pool_size?: number; fund_passed?: number; universe_size?: number;
  radar?: string | null;
  etf_rank?: { etf: string; theme: string; rs21: number | null; rs63: number | null; above_ma50: boolean }[];
  items: WatchItem[]; note?: string;
  catalyst_items?: CatalystItem[]; catalyst_scanned?: number;
}
interface CatalystItem {
  rank: number; symbol: string; sector: string; close: number; catalyst: string; fund_fail: string[];
  features?: { atr_pct?: number | null; fundamentals?: Fund };
  judgment: Judgment | null; headlines: string[];
}

export interface EarningsBrief {
  symbol: string; next_date: string; timing: string; days_to: number; held?: boolean;
  eps_avg?: number | null; eps_low?: number | null; eps_high?: number | null;
  stats: { n: number; beat_rate_pct?: number | null; avg_surprise_pct?: number | null;
    avg_abs_gap_pct?: number; max_abs_gap_pct?: number; up_days?: number; worst_day_pct?: number;
    best_day_pct?: number; avg_gap_in_atr?: number; worst_day_in_r?: number; stop_blown_count?: number };
  reactions: { date: string; surprise_pct: number | null; gap_pct: number; day_pct: number }[];
  ai: { expectations?: string; track_record?: string; watch_points?: string[];
    news_tone?: string; risk_note?: string } | null;
}

const TIMING: Record<string, string> = { AMC: "盘后", BMO: "盘前", unknown: "时段未知" };

function EarningsCard({ b }: { b: EarningsBrief }) {
  const s = b.stats;
  const urgent = b.days_to <= 2;
  return (
    <article className={`rounded-lg border p-4 ${urgent ? "border-warn/50 bg-warn/5" : "border-line bg-raised/40"}`}>
      <header className="flex items-start justify-between gap-3">
        <div>
          <span className="num text-lg font-semibold text-ink">{b.symbol}</span>
          {b.held && <span className="ml-2"><Badge tone="primary">持仓中</Badge></span>}
          <div className="mt-0.5 text-xs text-faint">
            {b.next_date} {TIMING[b.timing] ?? b.timing}
            {b.eps_avg != null && ` · EPS 预期 ${b.eps_avg.toFixed(2)}` +
              (b.eps_low != null && b.eps_high != null ? ` (${b.eps_low}~${b.eps_high})` : "")}
          </div>
        </div>
        <Badge tone={urgent ? "warn" : "neutral"}>{b.days_to === 0 ? "今天" : `${b.days_to} 天后`}</Badge>
      </header>
      {s.n > 0 && (
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
          <div><span className="text-faint">超预期率 </span><span className="num text-ink">{s.beat_rate_pct ?? "—"}%</span></div>
          <div><span className="text-faint">财报后上涨 </span><span className="num text-ink">{s.up_days}/{s.n}</span></div>
          <div><span className="text-faint">平均跳空 </span><span className="num text-ink">±{s.avg_abs_gap_pct}%</span></div>
          <div><span className="text-faint">最差当日 </span><span className="num text-down">{s.worst_day_pct}%</span></div>
          {s.avg_gap_in_atr != null && <div><span className="text-faint">跳空≈ </span><span className="num text-ink">{s.avg_gap_in_atr}×ATR</span></div>}
          {s.worst_day_in_r != null && <div><span className="text-faint">最差≈ </span><span className="num text-down">{s.worst_day_in_r}R</span></div>}
          {s.stop_blown_count != null && <div className="col-span-2"><span className="text-faint">一天跌穿止损 </span>
            <span className={`num ${s.stop_blown_count > 0 ? "text-down" : "text-ink"}`}>{s.stop_blown_count} 次</span></div>}
        </div>
      )}
      {b.reactions.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {b.reactions.map((r) => (
            <span key={r.date} title={`${r.date} 超预期 ${r.surprise_pct ?? "—"}% · 跳空 ${r.gap_pct}%`}
              className={`num rounded px-1.5 py-0.5 text-[11px] ${r.day_pct >= 0 ? "bg-up/10 text-up" : "bg-down/10 text-down"}`}>
              {r.date.slice(2, 7)} {r.day_pct >= 0 ? "+" : ""}{r.day_pct.toFixed(1)}%
            </span>
          ))}
        </div>
      )}
      {b.ai && (
        <div className="mt-3 space-y-1.5 text-sm leading-relaxed">
          {b.ai.news_tone && <div className="text-xs text-faint">前瞻新闻口径: <span className="text-dim">{b.ai.news_tone}</span></div>}
          {b.ai.expectations && <p className="text-ink"><span className="text-faint">预期 · </span>{b.ai.expectations}</p>}
          {b.ai.track_record && <p className="text-ink"><span className="text-faint">过往 · </span>{b.ai.track_record}</p>}
          {b.ai.watch_points && b.ai.watch_points.length > 0 && (
            <ul className="ml-4 list-disc text-dim">{b.ai.watch_points.map((w) => <li key={w}>{w}</li>)}</ul>
          )}
          {b.ai.risk_note && <p className="text-warn"><span className="text-faint">风险 · </span>{b.ai.risk_note}</p>}
        </div>
      )}
    </article>
  );
}

function EarningsLookup() {
  const [sym, setSym] = useState("");
  const [res, setRes] = useState<EarningsBrief | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div>
      <form className="flex gap-2" onSubmit={(e) => e.preventDefault()}>
        <input value={sym} onChange={(e) => setSym(e.target.value.toUpperCase())} placeholder="输入代码, 如 NVDA"
          className="focus-ring w-40 rounded-lg border border-line bg-raised px-3 py-2 text-sm text-ink placeholder:text-faint" />
        <Button busyLabel="研究中" disabled={!sym}
          onClick={async () => {
            setErr(null); setRes(null);
            try {
              const r = await api.post<EarningsBrief & { note?: string }>(`/api/earnings/brief/${sym}`);
              if (r.note) setErr(r.note); else setRes(r);
            } catch (e) { setErr(String(e)); }
          }}>查财报</Button>
      </form>
      {err && <div className="mt-2"><ErrorNote msg={err} /></div>}
      {res && <div className="mt-3"><EarningsCard b={res} /></div>}
    </div>
  );
}

const EVENT_NAMES: Record<string, string> = {
  earnings_beat: "财报超预期", earnings_miss: "财报不及预期", guidance_up: "上调指引",
  guidance_down: "下调指引", analyst_upgrade: "评级上调", analyst_downgrade: "评级下调",
  offering_dilution: "增发稀释", lawsuit_regulatory: "诉讼/监管", contract_product: "合同/产品",
  mna: "并购", insider_or_institution: "内部人/机构", macro_sector: "宏观/行业",
  price_action_only: "纯价格驱动", no_material_news: "无实质新闻", other: "其他",
};

function moodTone(s: number | null | undefined): "down" | "warn" | "neutral" | "up" {
  if (s == null) return "neutral";
  if (s < 25) return "down";
  if (s < 45) return "warn";
  if (s <= 55) return "neutral";
  return "up";
}
const TONE_TEXT = { down: "text-down", warn: "text-warn", neutral: "text-ink", up: "text-up" };
const TONE_BG = { down: "bg-down", warn: "bg-warn", neutral: "bg-dim", up: "bg-up" };
const TONE_STROKE = { down: "stroke-down", warn: "stroke-warn", neutral: "stroke-dim", up: "stroke-up" };

// 半圆仪表: 0 = 极度恐惧 (左) → 100 = 极度贪婪 (右)
function Gauge({ score }: { score: number | null }) {
  const R = 80, CX = 100, CY = 95;
  const arc = (a0: number, a1: number) => {
    const p = (a: number) => [CX - R * Math.cos((a / 100) * Math.PI), CY - R * Math.sin((a / 100) * Math.PI)];
    const [x0, y0] = p(a0), [x1, y1] = p(a1);
    return `M${x0.toFixed(1)},${y0.toFixed(1)} A${R},${R} 0 0 1 ${x1.toFixed(1)},${y1.toFixed(1)}`;
  };
  const bands: [number, number, keyof typeof TONE_STROKE][] = [
    [0, 25, "down"], [25, 45, "warn"], [45, 55, "neutral"], [55, 100, "up"],
  ];
  const s = score ?? 50;
  const ang = (s / 100) * Math.PI;
  const nx = CX - (R - 18) * Math.cos(ang), ny = CY - (R - 18) * Math.sin(ang);
  return (
    <svg viewBox="0 0 200 110" className="w-full max-w-[260px]" role="img"
      aria-label={`恐惧贪婪指数 ${score?.toFixed(0) ?? "未知"}`}>
      {bands.map(([a, b, t]) => (
        <path key={a} d={arc(a + 0.6, b - 0.6)} className={`${TONE_STROKE[t]} fill-none opacity-70`} strokeWidth={14} />
      ))}
      {score != null && (
        <>
          <line x1={CX} y1={CY} x2={nx} y2={ny} className="stroke-ink" strokeWidth={3} strokeLinecap="round" />
          <circle cx={CX} cy={CY} r={5} className="fill-ink" />
        </>
      )}
    </svg>
  );
}

function Delta({ now, prev, label }: { now: number | null; prev?: number; label: string }) {
  if (now == null || prev == null) return null;
  const d = now - prev;
  return (
    <div className="flex items-baseline justify-between text-xs">
      <span className="text-faint">{label}</span>
      <span className="num">
        <span className="text-dim">{prev.toFixed(0)}</span>
        <span className={`ml-2 ${d >= 0 ? "text-up" : "text-down"}`}>{d >= 0 ? "+" : ""}{d.toFixed(0)}</span>
      </span>
    </div>
  );
}

const CAUSE_ZH: Record<string, string> = {
  market: "大盘系统性", sector: "板块拖累", noise: "噪音 (无实质)", fundamental: "基本面",
};

export default function MarketPage() {
  const sent = useApi<SentimentResp>("/api/sentiment", 10 * 60_000);
  const wl = useApi<WatchResp>("/api/watchlist", 60_000);
  const earn = useApi<{ day?: string; items: EarningsBrief[] }>("/api/earnings/upcoming", 5 * 60_000);
  const earnBy = Object.fromEntries((earn.data?.items ?? []).map((b) => [b.symbol, b]));
  const L = sent.data?.latest;
  const tone = moodTone(L?.score);
  const items = wl.data?.items ?? [];

  return (
    <>
      <PageHeader
        title="市场雷达"
        desc="情绪 · 板块 · 波段观察名单 (短期波动大 + 基本面好) —— 观察轨道, 不下单; 情绪与 AI 研判只作参考"
        action={
          <div className="flex gap-2">
            <Button onClick={async () => { await api.post("/api/sentiment/refresh"); await sent.refresh(); }}
              busyLabel="刷新中">刷新情绪</Button>
            <Button variant="primary" busyLabel="研判中 (~1 分钟)"
              onClick={async () => { await api.post("/api/watchlist/run"); await wl.refresh(); }}>
              生成观察名单
            </Button>
          </div>
        }
      />

      {/* ① 情绪 */}
      <div className="mb-4 grid gap-4 lg:grid-cols-3">
        <Card title="CNN 恐惧贪婪指数">
          {sent.loading && <Skeleton rows={4} />}
          {sent.error && <ErrorNote msg={sent.error} />}
          {L && (
            <div className="flex flex-col items-center">
              <Gauge score={L.score} />
              <div className={`num -mt-2 text-4xl font-semibold ${TONE_TEXT[tone]}`}>
                {L.score != null ? L.score.toFixed(0) : "—"}
              </div>
              <div className={`mt-1 text-sm font-medium ${TONE_TEXT[tone]}`}>{L.label}</div>
              {L.stale && <div className="mt-1 text-xs text-warn">数据源暂不可用, 显示的是上次缓存</div>}
              <div className="mt-4 w-full space-y-1.5">
                <Delta now={L.score} prev={L.previous?.close} label="昨日收盘" />
                <Delta now={L.score} prev={L.previous?.week} label="一周前" />
                <Delta now={L.score} prev={L.previous?.month} label="一个月前" />
                <Delta now={L.score} prev={L.previous?.year} label="一年前" />
              </div>
            </div>
          )}
        </Card>

        <Card title="七个分项" className="lg:col-span-2">
          {sent.loading && <Skeleton rows={7} />}
          {L && (
            <ul className="space-y-3">
              {Object.entries(L.components).map(([k, c]) => {
                const t = moodTone(c.score);
                return (
                  <li key={k}>
                    <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
                      <span className="text-ink">{c.name}<span className="ml-2 text-xs text-faint">{c.desc}</span></span>
                      <span className={`num shrink-0 ${TONE_TEXT[t]}`}>{c.score?.toFixed(0) ?? "—"} · {c.label}</span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-raised">
                      <div className={`h-full rounded-full ${TONE_BG[t]}`} style={{ width: `${c.score ?? 0}%` }} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>

      <div className="mb-4 grid gap-4 lg:grid-cols-3">
        <Card title="恐惧贪婪 · 近一年" className="lg:col-span-2">
          <LineChart height={200}
            points={(sent.data?.history ?? []).map((h) => ({ date: h.day, value: h.score }))}
            formatValue={(v) => v.toFixed(0)} />
          <p className="mt-2 text-xs text-faint">
            0-25 极度恐惧 · 25-45 恐惧 · 45-55 中性 · 55-75 贪婪 · 75-100 极度贪婪。
            CNN 只给约一年历史, 系统每天落库自己攒更长的序列。
          </p>
        </Card>
        <div className="grid gap-4">
          <StatTile label="VIX 恐慌指数"
            value={sent.data?.vix ? sent.data.vix.vix.toFixed(2) : "—"}
            sub={sent.data?.vix ? `三个月 VIX ${sent.data.vix.vix3m.toFixed(2)} · ${sent.data.vix.date}` : undefined} />
          <StatTile label="VIX 期限结构 (VIX / VIX3M)"
            tone={sent.data?.vix?.ratio != null && sent.data.vix.ratio >= 1 ? "down" : "neutral"}
            value={sent.data?.vix?.ratio?.toFixed(3) ?? "—"}
            sub={sent.data?.vix?.ratio != null
              ? (sent.data.vix.ratio >= 1 ? "倒挂: 短期恐慌, 大盘状态自动降档" : "正常: 近月低于远月")
              : undefined} />
        </div>
      </div>

      {/* ② 板块 */}
      <div className="mb-4 grid gap-4 lg:grid-cols-3">
        <Card title="AI 板块雷达 (本地 qwen4)" className="lg:col-span-2">
          {wl.data?.radar
            ? <div className="whitespace-pre-wrap text-sm leading-relaxed text-ink">
                {wl.data.radar.replace(/^#+\s*/gm, "").replace(/\*\*/g, "").replace(/\n{3,}/g, "\n\n").trim()}
              </div>
            : <Empty>还没有雷达报告 —— 点「生成观察名单」, 或等盘前 08:30 自动生成。</Empty>}
        </Card>
        <Card title="主题 ETF 强弱 (21 日相对 SPY)">
          <ul className="space-y-1.5">
            {(wl.data?.etf_rank ?? []).map((e) => (
              <li key={e.etf} className="flex items-center justify-between text-sm">
                <span className="text-ink">
                  <span className="num mr-2 text-dim">{e.etf}</span>{e.theme}
                  {!e.above_ma50 && <span className="ml-1.5 text-xs text-faint">(50 日线下)</span>}
                </span>
                <span className={`num ${(e.rs21 ?? 0) >= 0 ? "text-up" : "text-down"}`}>
                  {e.rs21 != null ? `${e.rs21 >= 0 ? "+" : ""}${(e.rs21 * 100).toFixed(1)}%` : "—"}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      {/* ③ 财报提醒 (财报禁入/强平已关闭, 改为提醒 + AI 研判) */}
      <Card className="mb-4" title={`财报提醒 · ${earn.data?.items.length ?? 0} 只将在 14 天内公布`}
        action={<Button busyLabel="检查中" onClick={async () => { await api.post("/api/earnings/scan"); await earn.refresh(); }}>
          检查持仓/候选/观察名单</Button>}>
        <p className="mb-3 text-xs leading-relaxed text-faint">
          财报前不买、财报前强平两条规则已关闭。这里只提醒和汇总: 过往跳空用本地 K 线实算, 预期 vs 实际来自 yfinance,
          文字研判由本地 qwen4 汇总前瞻新闻。R = 典型止损距离 (2×当时 ATR); 「一天跌穿止损」= 持仓过财报会被一次性打穿的次数。
        </p>
        {earn.loading && <Skeleton rows={2} />}
        {!earn.loading && (earn.data?.items.length ?? 0) === 0 && <Empty>持仓、今日候选、观察名单里 14 天内没有财报。</Empty>}
        <div className="grid gap-3 lg:grid-cols-2">
          {(earn.data?.items ?? []).map((b) => <EarningsCard key={b.symbol} b={b} />)}
        </div>
        <div className="mt-5 border-t border-line pt-4">
          <div className="mb-2 text-xs text-dim">查任意股票的财报简报 (不受 14 天窗口限制)</div>
          <EarningsLookup />
        </div>
      </Card>

      {/* ④ 观察名单 */}
      <Card title={`波段观察名单 · 短期波动大 + 基本面好 (${items.length})`}
        action={wl.data?.signal_date &&
          <span className="text-xs text-faint">
            信号日 {wl.data.signal_date} · {wl.data.universe_size ?? "—"} 只 → 能交易且波动大 {wl.data.pool_size} 只
            → 基本面过关 {wl.data.fund_passed ?? "—"} 只
          </span>}>
        {wl.loading && <Skeleton rows={4} />}
        {wl.error && <ErrorNote msg={wl.error} />}
        {(wl.data as { stale_note?: string } | undefined)?.stale_note && (
          <p className="mb-3 text-xs text-warn">{(wl.data as { stale_note?: string }).stale_note}</p>
        )}
        {!wl.loading && items.length === 0 && <Empty>{wl.data?.note ?? "暂无观察名单"}</Empty>}
        <div className="grid gap-3 lg:grid-cols-2">
          {items.map((it) => {
            const j = it.judgment;
            return (
              <article key={it.symbol}
                className={`rounded-lg border p-4 ${it.veto ? "border-down/40 bg-down/5" : "border-line bg-raised/40"}`}>
                <header className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-baseline gap-2">
                      <span className="num text-xs text-faint">#{it.rank}</span>
                      <span className="num text-lg font-semibold text-ink">{it.symbol}</span>
                      <span className="num text-sm text-dim">${it.close}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-faint">{it.sector}{j?.theme ? ` · ${j.theme}` : ""}</div>
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    <span className="num text-xs text-dim">综合分 {it.score.toFixed(0)}</span>
                    {earnBy[it.symbol] && <Badge tone="warn">财报 {earnBy[it.symbol].days_to} 天后</Badge>}
                    {it.veto
                      ? <Badge tone="down">剔除</Badge>
                      : j?.event_type && <Badge tone={(j.sentiment ?? 0) > 0 ? "up" : (j.sentiment ?? 0) < 0 ? "down" : "neutral"}>
                          {EVENT_NAMES[j.event_type] ?? j.event_type}{j.materiality ? ` · ${j.materiality}` : ""}
                        </Badge>}
                  </div>
                </header>
                {it.features && (() => {
                  const f = it.features; const fd = f.fundamentals ?? {};
                  const pct = (v?: number | null, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
                  const nu = fd.net_upgrades_90d ?? 0;
                  return (
                    <dl className="num mt-3 grid grid-cols-3 gap-x-3 gap-y-1 text-xs sm:grid-cols-6">
                      <div><dt className="text-faint">ATR%</dt><dd className="text-ink">{pct(f.atr_pct, 1)}</dd></div>
                      <div><dt className="text-faint">5日振幅</dt><dd className="text-ink">{pct(f.range5_pct, 1)}</dd></div>
                      <div><dt className="text-faint">营收增速</dt><dd className="text-up">{pct(fd.rev_growth)}</dd></div>
                      <div><dt className="text-faint">毛利率</dt><dd className="text-ink">{pct(fd.gross_margin)}</dd></div>
                      <div><dt className="text-faint">股本稀释</dt><dd className="text-ink">{pct(fd.dilution_yoy, 1)}</dd></div>
                      <div><dt className="text-faint">90天评级</dt>
                        <dd className={nu > 0 ? "text-up" : nu < 0 ? "text-down" : "text-ink"}>
                          ↑{fd.upgrades_90d ?? 0} ↓{fd.downgrades_90d ?? 0}</dd></div>
                    </dl>
                  );
                })()}
                {it.features?.fundamentals?.name && (
                  <div className="mt-1 text-xs text-faint">{it.features.fundamentals.name} · {it.features.fundamentals.industry}</div>
                )}
                {it.veto && it.veto_reason && <p className="mt-2 text-xs text-down">剔除原因: {it.veto_reason}</p>}
                {j?.summary_zh && <p className="mt-2 text-sm leading-relaxed text-ink">{j.summary_zh}</p>}
                {j?.drop_cause && j.drop_cause !== "none" && (
                  <p className="mt-1 text-xs text-dim">
                    <span className={j.drop_cause === "fundamental" ? "text-down" : "text-warn"}>
                      走势主因: {CAUSE_ZH[j.drop_cause] ?? j.drop_cause}
                    </span>
                    {j.cause_evidence ? ` · ${j.cause_evidence}` : ""}
                  </p>
                )}
                {it.headlines.length > 0 && (
                  <ul className="mt-2 space-y-0.5">
                    {it.headlines.map((h) => <li key={h} className="truncate text-xs text-faint" title={h}>· {h}</li>)}
                  </ul>
                )}
              </article>
            );
          })}
        </div>
        <p className="mt-4 text-xs leading-relaxed text-faint">
          选股: 日均成交额 ≥ $100M 且股价 ≥ $10 → ATR% ≥ 3% → 基本面门槛 (营收同比 ≥ 10%、毛利率 ≥ 30%、
          经营现金流为正、一年股本稀释 ≤ 10%)。综合分 = 50% 波动 + 25% 营收增速 + 25% 近 90 天分析师净上调 (池内百分位)。
          不要求正在上涨 —— 在好公司身上做波动。基本面是 yfinance 当前快照, 能否进实盘待 SEC 时点财报回测裁决。
        </p>
      </Card>

      <Card title={`潜力股 · 账面未过但新闻已确定催化 (${wl.data?.catalyst_items?.length ?? 0})`}
        action={<span className="text-xs text-faint">基本面未过的高波动票里研判了 {wl.data?.catalyst_scanned ?? "—"} 只</span>}>
        {(wl.data?.catalyst_items ?? []).length === 0 && !wl.loading && (
          <p className="text-sm text-dim">本期没有符合条件的潜力股 (需要已正式公告的正面硬催化)。</p>
        )}
        <div className="grid gap-3 lg:grid-cols-2">
          {(wl.data?.catalyst_items ?? []).map((c) => {
            const fd = c.features?.fundamentals ?? {};
            return (
              <div key={c.symbol} className="rounded-lg border border-line bg-raised p-3">
                <div className="flex items-baseline justify-between gap-2">
                  <div className="flex items-baseline gap-2">
                    <span className="text-base font-semibold text-ink">{c.symbol}</span>
                    <span className="num text-xs text-dim">${c.close}</span>
                    <span className="text-xs text-faint">{fd.name}</span>
                  </div>
                  <span className="rounded bg-up/15 px-1.5 py-0.5 text-xs text-up">{c.catalyst}</span>
                </div>
                {c.judgment?.summary_zh && <p className="mt-2 text-sm text-ink">{c.judgment.summary_zh}</p>}
                <p className="num mt-2 text-xs text-faint">
                  ATR% {c.features?.atr_pct != null ? (c.features.atr_pct * 100).toFixed(1) : "—"}% ·
                  账面短板: {c.fund_fail.join("、")}
                </p>
                {(c.judgment?.risk_flags ?? []).length > 0 && (
                  <p className="mt-1 text-xs text-warn">风险: {(c.judgment?.risk_flags ?? []).join("、")}</p>
                )}
              </div>
            );
          })}
        </div>
        <p className="mt-4 text-xs leading-relaxed text-faint">
          收录条件 (代码判定, 非 AI 自报): 事件类型为签约/新产品、并购、上调指引、财报超预期或监管批准/政策落地;
          重要性 ≥ 2、方向为正、确实在讲这家公司、且已正式公告 (传闻和分析师观点不算); 不触发增发/诉讼/二元事件等否决。
          账面差的公司波动和风险都更大, 只观察不下单。
        </p>
      </Card>
    </>
  );
}
