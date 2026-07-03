// 后端 API 客户端 — 唯一的 fetch 出口, 页面组件不直接拼 URL。

const BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8500";
const TOKEN = process.env.NEXT_PUBLIC_API_TOKEN || "";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (TOKEN) headers["Authorization"] = `Bearer ${TOKEN}`;
  const resp = await fetch(`${BASE}${path}`, { ...init, headers, cache: "no-store" });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      detail = body.detail || JSON.stringify(body);
    } catch { /* 保持 statusText */ }
    throw new Error(detail);
  }
  return resp.json();
}

export const api = {
  get: <T>(path: string) => req<T>(path),
  post: <T>(path: string, body?: unknown) =>
    req<T>(path, { method: "POST", body: body ? JSON.stringify(body) : undefined }),
};

// ---- 类型 (与后端响应对齐, 宽松可选) ----

export interface Plan {
  id: number;
  trade_date: string;
  symbol: string;
  setup: string;
  signal_close: number | null;
  entry_price: number | null;
  stop_init: number | null;
  target1: number | null;
  target2: number | null;
  qty: number | null;
  risk_dollars: number | null;
  score: number | null;
  sector: string | null;
  status: string;
  block_reason: string | null;
  features_json: string | null;
}

export interface Position {
  id: number;
  symbol: string;
  qty: number;
  qty_opened: number;
  avg_entry_price: number | null;
  status: string;
  mgmt_stage: number;
  stop_current: number | null;
  target1: number | null;
  target2: number | null;
  opened_date: string | null;
  time_stop_date: string | null;
  closed_date: string | null;
  realized_pnl: number | null;
  return_pct: number | null;
  holding_days: number | null;
  exit_reason: string | null;
  last_price?: number | null;
  r_now?: number | null;
  mae: number | null;
  mfe: number | null;
}

export interface DailyPnl {
  day: string;
  realized_pnl: number | null;
  equity_close: number | null;
  green: number | null;
  entries_count: number | null;
  exits_count: number | null;
  breaker_state: string | null;
}

export interface Regime {
  day: string;
  state: string;
  spy_close: number | null;
  ma50: number | null;
  ma200: number | null;
  dist_days_25: number | null;
  max_positions_allowed: number | null;
  detail?: { note?: string; allowed_setups?: string[] };
}

export const SETUP_NAMES: Record<string, string> = {
  pullback_ma: "回踩均线",
  breakout_volume: "放量突破",
  oversold_snapback: "超跌反弹",
};

export const EXIT_REASON_NAMES: Record<string, string> = {
  stop: "止损",
  t1_then_stop: "T1后保本止损",
  target2: "T2止盈",
  time_stop: "时间止损",
  t1_then_time: "T1后时停",
  manual: "手动平仓",
  earnings_exit: "财报前强平",
  closed: "已平仓",
  unknown: "异常",
};

export const fmtUsd = (v: number | null | undefined, digits = 2) =>
  v == null ? "—" : v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const fmtPct = (v: number | null | undefined, digits = 1) =>
  v == null ? "—" : `${v.toFixed(digits)}%`;
