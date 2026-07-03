"use client";

// R 进度条: -1R(止损) ←— 0 —→ +2R(T2)。当前价位置 + T1/保本刻度。

export default function RProgress({ rNow, stage }: { rNow: number | null | undefined; stage: number }) {
  const min = -1.2, max = 2.2;
  const clamp = (v: number) => Math.min(max, Math.max(min, v));
  const pct = (v: number) => ((clamp(v) - min) / (max - min)) * 100;
  const r = rNow ?? 0;
  const tone = r >= 0 ? "bg-up" : "bg-down";

  return (
    <div aria-label={`当前 ${r >= 0 ? "+" : ""}${r.toFixed(2)}R`} className="w-full min-w-[140px]">
      <div className="relative h-2 overflow-hidden rounded-full bg-raised">
        {/* 零轴到当前的填充 */}
        <div
          className={`absolute top-0 h-full ${tone} opacity-80`}
          style={r >= 0
            ? { left: `${pct(0)}%`, width: `${pct(r) - pct(0)}%` }
            : { left: `${pct(r)}%`, width: `${pct(0) - pct(r)}%` }}
        />
        {/* 刻度: -1R 止损 / 0 / +0.75 T1 / +2 T2 */}
        {[-1, 0, 0.75, 2].map((tick) => (
          <div key={tick} className="absolute top-0 h-full w-px bg-line" style={{ left: `${pct(tick)}%` }} />
        ))}
      </div>
      <div className="num mt-1 flex justify-between text-[10px] text-faint">
        <span>-1R</span>
        <span className={r >= 0 ? "text-up" : "text-down"}>
          {r >= 0 ? "+" : ""}{r.toFixed(2)}R{stage >= 1 ? " · 已保本" : ""}
        </span>
        <span>+2R</span>
      </div>
    </div>
  );
}
