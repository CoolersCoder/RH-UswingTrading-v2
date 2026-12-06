"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity, BookOpen, CalendarDays, FlaskConical, LayoutDashboard,
  Gauge, LineChart, NotebookPen, ShieldAlert, Sparkles,
} from "lucide-react";

const groups: { title: string; items: { href: string; label: string; icon: typeof LayoutDashboard }[] }[] = [
  { title: "盯盘", items: [
    { href: "/", label: "今日", icon: LayoutDashboard },
    { href: "/positions", label: "持仓", icon: Activity },
    { href: "/market", label: "市场雷达", icon: Gauge },
  ]},
  { title: "复盘", items: [
    { href: "/calendar", label: "绿日日历", icon: CalendarDays },
    { href: "/equity", label: "权益曲线", icon: LineChart },
    { href: "/coach", label: "AI 教练", icon: Sparkles },
    { href: "/journal", label: "日志", icon: NotebookPen },
  ]},
  { title: "系统", items: [
    { href: "/risk", label: "风控", icon: ShieldAlert },
    { href: "/backtest", label: "回测", icon: FlaskConical },
    { href: "/guide", label: "读懂系统", icon: BookOpen },
  ]},
];

export default function Nav() {
  const pathname = usePathname();
  return (
    <nav className="sticky top-0 hidden h-dvh w-52 shrink-0 flex-col border-r border-line bg-surface/60 px-3 py-6 md:flex"
      aria-label="主导航">
      <div className="mb-8 px-3">
        <div className="text-sm font-semibold tracking-wide text-ink">RH Swing v2</div>
        <div className="mt-0.5 text-xs text-faint">纸面验证 · 风控优先</div>
      </div>
      <div className="space-y-5">
        {groups.map((g) => (
          <div key={g.title}>
            <div className="mb-1 px-3 text-[10px] font-semibold uppercase tracking-widest text-faint">
              {g.title}
            </div>
            <ul className="space-y-0.5">
              {g.items.map(({ href, label, icon: Icon }) => {
                const active = pathname === href;
                return (
                  <li key={href}>
                    <Link
                      href={href}
                      aria-current={active ? "page" : undefined}
                      className={`focus-ring flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition-colors duration-150 ${
                        active
                          ? "bg-primary/15 font-medium text-ink"
                          : "text-dim hover:bg-raised hover:text-ink"
                      }`}
                    >
                      <Icon size={17} strokeWidth={2} aria-hidden />
                      {label}
                      {active && <span className="ml-auto h-1.5 w-1.5 rounded-full bg-primary" aria-hidden />}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
      <div className="mt-auto px-3 text-[11px] leading-relaxed text-faint">
        历史回测与纸面模拟均不构成收益承诺。
      </div>
      {/* 移动端: 底部导航 */}
    </nav>
  );
}
