"use client";

// 持仓: R 进度条 + 梯子阶段 + 手动平仓; 下方为最近平仓记录。

import { useApi } from "@/hooks/useApi";
import { api, EXIT_REASON_NAMES, fmtPct, fmtUsd, Position } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader, PnLValue, Skeleton } from "@/components/ui";
import RProgress from "@/components/RProgress";
import Term from "@/components/Term";

interface AccountSnapshot {
  cash: number;
  invested_cost: number;
  market_value: number;
  equity: number;
}

interface BookSummary {
  positions: number;
  account?: AccountSnapshot | null;
  avg_pairwise_corr?: number | null;
  max_pairwise_corr?: number | null;
  portfolio_beta?: number | null;
}

export default function PositionsPage() {
  const open = useApi<{ open: Position[]; summary?: BookSummary }>("/api/positions", 30_000);
  const closed = useApi<{ closed: Position[] }>("/api/positions/closed?limit=50", 60_000);

  return (
    <>
      <PageHeader title="持仓" desc="梯子阶段: 全仓 → T1 半仓落袋+保本 → T2/时停" />

      {open.data?.summary?.account && (() => {
        const a = open.data.summary.account;
        const upnl = a.market_value - a.invested_cost;
        return (
          <div className="num mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-line bg-raised px-4 py-3">
              <div className="text-xs text-faint">手头现金</div>
              <div className="mt-1 text-lg font-semibold text-ink">{fmtUsd(a.cash)}</div>
            </div>
            <div className="rounded-xl border border-line bg-raised px-4 py-3">
              <div className="text-xs text-faint">投入成本</div>
              <div className="mt-1 text-lg font-semibold text-ink">{fmtUsd(a.invested_cost)}</div>
            </div>
            <div className="rounded-xl border border-line bg-raised px-4 py-3">
              <div className="text-xs text-faint">持仓市值</div>
              <div className="mt-1 text-lg font-semibold text-ink">{fmtUsd(a.market_value)}</div>
              <div className={`text-xs ${upnl >= 0 ? "text-up" : "text-down"}`}>
                浮盈 {upnl >= 0 ? "+" : ""}{fmtUsd(upnl)}
              </div>
            </div>
            <div className="rounded-xl border border-line bg-raised px-4 py-3">
              <div className="text-xs text-faint">总权益</div>
              <div className="mt-1 text-lg font-semibold text-ink">{fmtUsd(a.equity)}</div>
            </div>
          </div>
        );
      })()}

      {open.data?.summary && open.data.summary.positions > 1 && (
        <div className="num mb-4 flex flex-wrap gap-2 text-xs">
          <span className="rounded-full border border-line bg-raised px-3 py-1.5 text-dim">
            <Term k="corr">平均相关性</Term>{" "}
            <span className={`font-semibold ${(open.data.summary.avg_pairwise_corr ?? 0) > 0.6 ? "text-warn" : "text-ink"}`}>
              {open.data.summary.avg_pairwise_corr ?? "—"}
            </span>
          </span>
          <span className="rounded-full border border-line bg-raised px-3 py-1.5 text-dim">
            最高相关对{" "}
            <span className={`font-semibold ${(open.data.summary.max_pairwise_corr ?? 0) > 0.7 ? "text-warn" : "text-ink"}`}>
              {open.data.summary.max_pairwise_corr ?? "—"}
            </span>
          </span>
          <span className="rounded-full border border-line bg-raised px-3 py-1.5 text-dim">
            <Term k="beta">组合 Beta</Term>{" "}
            <span className="font-semibold text-ink">{open.data.summary.portfolio_beta ?? "—"}</span>
          </span>
        </div>
      )}

      <Card title={`当前持仓 (${open.data?.open.length ?? 0})`} className="mb-4">
        {open.loading && <Skeleton rows={3} />}
        {open.error && <ErrorNote msg={open.error} />}
        {open.data && open.data.open.length === 0 && <Empty>空仓中</Empty>}
        <div className="overflow-x-auto">
          {open.data && open.data.open.length > 0 && (
            <table className="w-full min-w-[720px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-faint">
                  <th className="pb-2 pr-3 font-medium">标的</th>
                  <th className="pb-2 pr-3 font-medium">阶段</th>
                  <th className="pb-2 pr-3 text-right font-medium">数量</th>
                  <th className="pb-2 pr-3 text-right font-medium">成本</th>
                  <th className="pb-2 pr-3 text-right font-medium">现价</th>
                  <th className="pb-2 pr-3 text-right font-medium">浮动盈亏</th>
                  <th className="pb-2 pr-3 text-right font-medium">止损</th>
                  <th className="pb-2 pr-3 font-medium"><Term k="R">R 进度</Term></th>
                  <th className="pb-2 pr-3 font-medium">时停日</th>
                  <th className="pb-2 font-medium sr-only">操作</th>
                </tr>
              </thead>
              <tbody className="num">
                {open.data.open.map((p) => {
                  const upnl = p.last_price != null && p.avg_entry_price != null
                    ? (p.last_price - p.avg_entry_price) * p.qty : null;
                  const upnlPct = upnl != null && p.avg_entry_price
                    ? ((p.last_price! / p.avg_entry_price) - 1) * 100 : null;
                  return (
                  <tr key={p.id} className="border-b border-line/50 transition-colors duration-150 hover:bg-raised/40">
                    <td className="py-3 pr-3 text-[15px] font-semibold">{p.symbol}</td>
                    <td className="py-3 pr-3">
                      <Badge tone={p.mgmt_stage >= 1 ? "up" : "primary"}>
                        {p.mgmt_stage >= 1 ? "T1已落袋" : "全仓"}
                      </Badge>
                    </td>
                    <td className="py-3 pr-3 text-right">{p.qty}</td>
                    <td className="py-3 pr-3 text-right">{fmtUsd(p.avg_entry_price)}</td>
                    <td className="py-3 pr-3 text-right">{fmtUsd(p.last_price)}</td>
                    <td className="py-3 pr-3 text-right"><PnLValue value={upnl} pct={upnlPct} /></td>
                    <td className="py-3 pr-3 text-right text-down">{fmtUsd(p.stop_current)}</td>
                    <td className="py-3 pr-3"><RProgress rNow={p.r_now} stage={p.mgmt_stage} /></td>
                    <td className="py-3 pr-3 text-xs text-dim">{p.time_stop_date ?? "—"}</td>
                    <td className="py-3 text-right">
                      <Button variant="danger"
                        onClick={async () => {
                          if (!window.confirm(`确认市价平仓 ${p.symbol}? 将撤销其全部挂单。`)) return;
                          await api.post(`/api/positions/${p.id}/close`);
                          await open.refresh();
                        }}>
                        平仓
                      </Button>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </Card>

      <Card title="最近平仓">
        {closed.data && closed.data.closed.length === 0 && <Empty>还没有平仓记录</Empty>}
        <div className="overflow-x-auto">
          {closed.data && closed.data.closed.length > 0 && (
            <table className="w-full min-w-[640px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-faint">
                  <th className="pb-2 pr-3 font-medium">标的</th>
                  <th className="pb-2 pr-3 font-medium">买入日</th>
                  <th className="pb-2 pr-3 font-medium">平仓日</th>
                  <th className="pb-2 pr-3 font-medium">退出原因</th>
                  <th className="pb-2 pr-3 text-right font-medium">持仓天数</th>
                  <th className="pb-2 pr-3 text-right font-medium">已实现盈亏</th>
                  <th className="pb-2 text-right font-medium">收益率</th>
                </tr>
              </thead>
              <tbody className="num">
                {closed.data.closed.map((p) => {
                  const pnl = p.realized_pnl ?? 0;
                  return (
                    <tr key={p.id} className="border-b border-line/50">
                      <td className="py-2.5 pr-3 font-semibold">{p.symbol}</td>
                      <td className="py-2.5 pr-3 text-dim">{p.opened_date ?? "—"}</td>
                      <td className="py-2.5 pr-3 text-dim">{p.closed_date ?? "—"}</td>
                      <td className="py-2.5 pr-3">
                        <Badge tone={pnl >= 0 ? "up" : "down"}>
                          {EXIT_REASON_NAMES[p.exit_reason ?? ""] ?? p.exit_reason ?? "—"}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3 text-right">{p.holding_days ?? "—"}</td>
                      <td className={`py-2.5 pr-3 text-right font-medium ${pnl >= 0 ? "text-up" : "text-down"}`}>
                        {pnl >= 0 ? "+" : ""}{fmtUsd(pnl)}
                      </td>
                      <td className={`py-2.5 text-right ${(p.return_pct ?? 0) >= 0 ? "text-up" : "text-down"}`}>
                        {fmtPct(p.return_pct)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </Card>
    </>
  );
}
