"use client";

// 风控面板: kill switch + 熔断状态 + 限额一览 + 账户健康。

import { OctagonX, Play } from "lucide-react";
import { useApi } from "@/hooks/useApi";
import { api, fmtUsd } from "@/lib/api";
import { Badge, Button, Card, ErrorNote, PageHeader, StatTile } from "@/components/ui";

interface WorstCase {
  positions: number;
  total_stop_loss: number;
  pct_of_equity: number | null;
  detail: { symbol: string; loss: number }[];
}

interface RiskInfo {
  config: Record<string, number | boolean | string>;
  breaker_today: string;
  worst_case?: WorstCase;
  account: {
    account_number?: string; equity?: string; last_equity?: string;
    buying_power?: string; paper?: boolean; error?: string;
  } | null;
}

const LIMIT_LABELS: [string, string, (v: number) => string][] = [
  ["risk_per_trade_pct", "单笔风险", (v) => `${(v * 100).toFixed(2)}%`],
  ["max_concurrent_positions", "最大并发仓位", (v) => `${v}`],
  ["max_new_entries_per_day", "每日新入场上限", (v) => `${v}`],
  ["max_position_pct", "单仓集中度上限", (v) => `${(v * 100).toFixed(0)}%`],
  ["max_sector_positions", "每行业仓位上限", (v) => `${v}`],
  ["max_gross_exposure_pct", "总敞口上限", (v) => `${(v * 100).toFixed(0)}%`],
  ["max_order_notional", "单笔金额上限", (v) => `$${v.toLocaleString()}`],
  ["daily_loss_soft_pct", "软熔断 (禁新入场)", (v) => `-${(v * 100).toFixed(1)}%`],
  ["daily_loss_hard_pct", "硬熔断 (撤单+锁定)", (v) => `-${(v * 100).toFixed(1)}%`],
];

export default function RiskPage() {
  const { data, error, refresh } = useApi<RiskInfo>("/api/risk", 30_000);
  const halted = Boolean(data?.config?.halted);
  const acct = data?.account;

  return (
    <>
      <PageHeader title="风控" desc="所有下单路径必经 enforce_pre_trade 唯一闸门 —— 这页就是它的仪表盘" />

      {error && <div className="mb-4"><ErrorNote msg={error} /></div>}

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="账户净值" value={acct?.equity ? `$${fmtUsd(Number(acct.equity), 0)}` : "未连接"}
          sub={acct?.paper ? `纸面账户 ${acct.account_number ?? ""}` : acct?.error ?? "请配置 APCA 密钥"} />
        <StatTile label="昨收净值" value={acct?.last_equity ? `$${fmtUsd(Number(acct.last_equity), 0)}` : "—"} />
        <StatTile label="购买力" value={acct?.buying_power ? `$${fmtUsd(Number(acct.buying_power), 0)}` : "—"} />
        <StatTile label="当日熔断" value={data?.breaker_today === "none" ? "未触发" : data?.breaker_today ?? "—"}
          tone={data?.breaker_today === "none" ? "up" : "down"} />
      </div>

      <Card title="最坏情况 (每晚看一眼, 睡得着的那种数字)" className="mb-4">
        {data?.worst_case && data.worst_case.positions > 0 ? (
          <>
            <p className="text-sm leading-relaxed text-dim">
              当前 {data.worst_case.positions} 笔持仓, 若明天<span className="text-ink font-medium">全部打止损</span>,
              你总共亏
              <span className="num mx-1 text-lg font-semibold text-down">
                ${fmtUsd(data.worst_case.total_stop_loss, 0)}
              </span>
              {data.worst_case.pct_of_equity != null && (
                <>（账户的 <span className="num font-semibold text-down">{data.worst_case.pct_of_equity}%</span>）</>
              )}
              。这已是结构上的下限 —— 除非跳空穿透止损 (财报强平规则就是防这个的)。
            </p>
            <div className="num mt-3 flex flex-wrap gap-2 text-xs">
              {data.worst_case.detail.map((d) => (
                <span key={d.symbol} className="rounded-md border border-line bg-raised px-2 py-1 text-dim">
                  {d.symbol} −${fmtUsd(d.loss, 0)}
                </span>
              ))}
            </div>
          </>
        ) : (
          <p className="text-sm text-dim">当前空仓 —— 最坏情况是 $0。资金完好等机会。</p>
        )}
      </Card>

      <Card title="全局开关" className="mb-4"
        action={<Badge tone={halted ? "down" : "up"}>{halted ? "已停机" : "运行中"}</Badge>}>
        <p className="mb-3 text-sm text-dim">
          HALT_TRADING 停机后拒绝一切下单 (包括自动任务)。恢复前请先想清楚当初为什么按下它。
        </p>
        {halted ? (
          <Button variant="primary" onClick={async () => { await api.post("/api/risk/resume"); await refresh(); }}>
            <Play size={14} aria-hidden /> 恢复交易
          </Button>
        ) : (
          <Button variant="danger" onClick={async () => {
            if (!window.confirm("确认停机? 所有下单 (含梯子挂单/自愈) 都会被拒绝。")) return;
            await api.post("/api/risk/halt");
            await refresh();
          }}>
            <OctagonX size={14} aria-hidden /> 紧急停机
          </Button>
        )}
      </Card>

      <Card title="限额配置 (.env)">
        <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {LIMIT_LABELS.map(([key, label, fmt]) => {
            const v = data?.config?.[key];
            return (
              <li key={key} className="flex items-center justify-between rounded-lg border border-line bg-raised/40 px-3.5 py-2.5 text-sm">
                <span className="text-dim">{label}</span>
                <span className="num font-semibold text-ink">{typeof v === "number" ? fmt(v) : "—"}</span>
              </li>
            );
          })}
        </ul>
        <p className="mt-3 text-xs text-faint">
          修改限额请编辑 .env 后重启后端 —— 故意不做成网页可改, 防止上头时手滑放大风险。
        </p>
      </Card>
    </>
  );
}
