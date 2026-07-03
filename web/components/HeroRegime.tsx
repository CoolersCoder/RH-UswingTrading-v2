"use client";

// 盘面红绿灯 — 职业操盘手看盘的第一眼: 今天这个市场能不能做。
// 大色块 + 图标 + 一句人话, 色盲也能靠图标/文字读懂 (color-not-only)。

import { CloudOff, ShieldAlert, ShieldCheck } from "lucide-react";
import type { Regime } from "@/lib/api";

const STATES = {
  risk_on: {
    label: "绿灯 · 正常出击",
    icon: ShieldCheck,
    frame: "border-up/40 bg-up/10",
    iconCls: "text-up",
    plain: "大盘环境健康, 系统按计划全额部署。",
  },
  caution: {
    label: "黄灯 · 谨慎出手",
    icon: ShieldAlert,
    frame: "border-warn/40 bg-warn/10",
    iconCls: "text-warn",
    plain: "有风险信号, 仓位上限减半, 不追高只低吸。",
  },
  risk_off: {
    label: "红灯 · 空仓观望",
    icon: CloudOff,
    frame: "border-down/40 bg-down/10",
    iconCls: "text-down",
    plain: "大盘破位, 系统拒绝开新仓 —— 现金也是仓位。",
  },
  unknown: {
    label: "数据不足",
    icon: CloudOff,
    frame: "border-line bg-raised/40",
    iconCls: "text-faint",
    plain: "等待数据更新。",
  },
} as const;

export default function HeroRegime({ regime }: { regime: Regime | null }) {
  const s = STATES[(regime?.state as keyof typeof STATES) ?? "unknown"] ?? STATES.unknown;
  const Icon = s.icon;
  const det = regime?.detail;
  return (
    <section aria-label="盘面红绿灯"
      className={`mb-4 flex items-start gap-4 rounded-xl border px-5 py-4 ${s.frame}`}>
      <Icon size={34} strokeWidth={2} className={`${s.iconCls} mt-0.5 shrink-0`} aria-hidden />
      <div className="min-w-0">
        <div className="text-base font-semibold text-ink">{s.label}</div>
        <p className="mt-0.5 text-sm leading-relaxed text-dim">
          {det?.note || s.plain}
        </p>
        <div className="num mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-faint">
          <span>SPY {regime?.spy_close ?? "—"}</span>
          <span>50日线 {regime?.ma50 ?? "—"}</span>
          <span>200日线 {regime?.ma200 ?? "—"}</span>
          <span>派发日 {regime?.dist_days_25 ?? "—"}/25</span>
          {det && "vix_ratio" in det && (det as Record<string, unknown>).vix_ratio != null && (
            <span>VIX比值 {String((det as Record<string, unknown>).vix_ratio)}</span>
          )}
        </div>
      </div>
    </section>
  );
}
