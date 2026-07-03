"use client";

import { Badge } from "./ui";
import type { Regime } from "@/lib/api";

const STATES: Record<string, { label: string; tone: "up" | "warn" | "down" | "neutral" }> = {
  risk_on: { label: "全额部署", tone: "up" },
  caution: { label: "谨慎 · 仓位减半", tone: "warn" },
  risk_off: { label: "空仓观望", tone: "down" },
  unknown: { label: "数据不足", tone: "neutral" },
};

export default function RegimeBadge({ regime }: { regime: Regime | null }) {
  if (!regime) return <Badge tone="neutral">加载中</Badge>;
  const s = STATES[regime.state] ?? STATES.unknown;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone={s.tone}>{s.label}</Badge>
      <span className="num text-xs text-dim">
        SPY {regime.spy_close ?? "—"} · 50MA {regime.ma50 ?? "—"} · 200MA {regime.ma200 ?? "—"} ·
        派发日 {regime.dist_days_25 ?? "—"}/25
      </span>
    </div>
  );
}
