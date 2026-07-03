"use client";

// 轻量 SVG 折线图 (零依赖): 权益曲线用。悬停显示十字与数值。

import { useMemo, useState } from "react";

interface Point { date: string; value: number }

export default function LineChart({ points, height = 260, formatValue }: {
  points: Point[]; height?: number; formatValue?: (v: number) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 800, H = height, PAD = { l: 8, r: 8, t: 12, b: 22 };

  const { path, area, xs, ys, min, max } = useMemo(() => {
    if (!points.length) return { path: "", area: "", xs: [] as number[], ys: [] as number[], min: 0, max: 1 };
    const vals = points.map((p) => p.value);
    const mn = Math.min(...vals), mx = Math.max(...vals);
    const span = mx - mn || 1;
    const xs = points.map((_, i) => PAD.l + (i / Math.max(points.length - 1, 1)) * (W - PAD.l - PAD.r));
    const ys = points.map((p) => PAD.t + (1 - (p.value - mn) / span) * (H - PAD.t - PAD.b));
    const d = xs.map((x, i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${ys[i].toFixed(1)}`).join("");
    const a = `${d}L${xs[xs.length - 1]},${H - PAD.b}L${xs[0]},${H - PAD.b}Z`;
    return { path: d, area: a, xs, ys, min: mn, max: mx };
  }, [points, H]);

  if (!points.length) {
    return <div className="flex h-40 items-center justify-center text-sm text-faint">暂无数据</div>;
  }
  const fmt = formatValue ?? ((v: number) => v.toLocaleString());
  const hi = hover != null ? points[hover] : null;

  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full"
        role="img"
        aria-label={`折线图: 区间 ${fmt(min)} 至 ${fmt(max)}`}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const x = ((e.clientX - rect.left) / rect.width) * W;
          let best = 0, bd = Infinity;
          xs.forEach((px, i) => { const d = Math.abs(px - x); if (d < bd) { bd = d; best = i; } });
          setHover(best);
        }}
        onMouseLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="eqfill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#3B82F6" stopOpacity="0.25" />
            <stop offset="100%" stopColor="#3B82F6" stopOpacity="0" />
          </linearGradient>
        </defs>
        {/* 网格线 (低对比) */}
        {[0.25, 0.5, 0.75].map((f) => (
          <line key={f} x1={PAD.l} x2={W - PAD.r} y1={PAD.t + f * (H - PAD.t - PAD.b)}
            y2={PAD.t + f * (H - PAD.t - PAD.b)} stroke="#1F2A3C" strokeWidth="1" />
        ))}
        <path d={area} fill="url(#eqfill)" />
        <path d={path} fill="none" stroke="#3B82F6" strokeWidth="2" strokeLinejoin="round" />
        {hi && hover != null && (
          <g>
            <line x1={xs[hover]} x2={xs[hover]} y1={PAD.t} y2={H - PAD.b} stroke="#5A6B82" strokeDasharray="3,3" />
            <circle cx={xs[hover]} cy={ys[hover]} r="3.5" fill="#3B82F6" stroke="#0B0F17" strokeWidth="1.5" />
          </g>
        )}
      </svg>
      {hi && (
        <div className="pointer-events-none absolute left-2 top-1 rounded-md border border-line bg-raised px-2.5 py-1 text-xs shadow-lg">
          <span className="text-dim">{hi.date}</span>
          <span className="num ml-2 font-medium text-ink">{fmt(hi.value)}</span>
        </div>
      )}
    </div>
  );
}
