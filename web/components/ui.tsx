"use client";

// 基础 UI 原语 — 统一交互态/焦点环/语义色, 页面不写裸样式变体。

import { Loader2 } from "lucide-react";
import { ReactNode, useState } from "react";

export function Card({ title, action, children, className = "" }: {
  title?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={`card p-5 ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function StatTile({ label, value, sub, tone = "neutral" }: {
  label: string; value: ReactNode; sub?: ReactNode; tone?: "neutral" | "up" | "down" | "warn";
}) {
  const toneCls = { neutral: "text-ink", up: "text-up", down: "text-down", warn: "text-warn" }[tone];
  return (
    <div className="card p-4">
      <div className="text-xs text-dim">{label}</div>
      <div className={`num mt-1.5 text-xl font-semibold leading-tight ${toneCls}`}>{value}</div>
      {sub && <div className="mt-1 text-xs text-faint">{sub}</div>}
    </div>
  );
}

export function Badge({ children, tone = "neutral" }: {
  children: ReactNode; tone?: "neutral" | "up" | "down" | "warn" | "primary";
}) {
  const cls = {
    neutral: "bg-raised text-dim border-line",
    up: "bg-up/10 text-up border-up/30",
    down: "bg-down/10 text-down border-down/30",
    warn: "bg-warn/10 text-warn border-warn/30",
    primary: "bg-primary/10 text-primary border-primary/30",
  }[tone];
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${cls}`}>
      {children}
    </span>
  );
}

export function Button({ children, onClick, variant = "default", disabled, busyLabel }: {
  children: ReactNode;
  onClick?: () => Promise<unknown> | void;
  variant?: "default" | "primary" | "danger" | "ghost";
  disabled?: boolean;
  busyLabel?: string;
}) {
  const [busy, setBusy] = useState(false);
  const cls = {
    default: "border-line bg-raised text-ink hover:bg-raised/70",
    primary: "border-primary/50 bg-primary/90 text-white hover:bg-primary",
    danger: "border-down/50 bg-down/90 text-white hover:bg-down",
    ghost: "border-transparent bg-transparent text-dim hover:bg-raised hover:text-ink",
  }[variant];
  return (
    <button
      type="button"
      disabled={disabled || busy}
      onClick={async () => {
        if (!onClick) return;
        setBusy(true);
        try {
          await onClick();
        } finally {
          setBusy(false);
        }
      }}
      className={`focus-ring inline-flex min-h-[38px] cursor-pointer items-center justify-center gap-2 rounded-lg border px-3.5 py-1.5 text-sm font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-40 ${cls}`}
    >
      {busy && <Loader2 size={14} className="animate-spin" aria-hidden />}
      {busy && busyLabel ? busyLabel : children}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-line py-10 text-center text-sm text-faint">
      {children}
    </div>
  );
}

export function ErrorNote({ msg }: { msg: string }) {
  return (
    <div role="alert" className="rounded-lg border border-down/30 bg-down/10 px-4 py-3 text-sm text-down">
      {msg}
    </div>
  );
}

export function Skeleton({ rows = 3, className = "" }: { rows?: number; className?: string }) {
  return (
    <div aria-hidden className={`animate-pulse space-y-3 ${className}`}>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="h-4 rounded bg-raised" style={{ width: `${90 - i * 12}%` }} />
      ))}
    </div>
  );
}

/** 盈亏数值: 颜色 + ▲▼ 三角双通道表达 (色盲也能读)。 */
export function PnLValue({ value, pct, digits = 2, className = "" }: {
  value: number | null | undefined; pct?: number | null; digits?: number; className?: string;
}) {
  if (value == null) return <span className={`num text-faint ${className}`}>—</span>;
  const up = value >= 0;
  return (
    <span className={`num font-medium ${up ? "text-up" : "text-down"} ${className}`}>
      <span aria-hidden className="mr-0.5 text-[0.8em]">{up ? "▲" : "▼"}</span>
      {up ? "+" : "−"}${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}
      {pct != null && <span className="ml-1 text-[0.85em] opacity-80">({up ? "+" : ""}{pct.toFixed(2)}%)</span>}
    </span>
  );
}

export function PageHeader({ title, desc, action }: {
  title: string; desc?: string; action?: ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold text-ink">{title}</h1>
        {desc && <p className="mt-1 text-sm text-dim">{desc}</p>}
      </div>
      {action}
    </header>
  );
}
