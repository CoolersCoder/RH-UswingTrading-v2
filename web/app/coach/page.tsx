"use client";

// AI 教练 — 三个 AI 助手的输出汇聚地: 周度复盘(主角) / 事件雷达 / 异动哨兵。
// 设计原则: AI 只解读不决策, 页面上每处都强调这一点。

import { Radar, ScrollText, Siren } from "lucide-react";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader, Skeleton } from "@/components/ui";

interface AiEntry { day: string | null; text: string | null; created_at?: number }
interface JournalEntry { id: number; day: string | null; symbol: string | null; text: string | null }

export default function CoachPage() {
  const latest = useApi<{ ai_weekly: AiEntry | null; ai_radar: AiEntry | null }>("/api/ai/latest", 60_000);
  const sentinels = useApi<{ entries: JournalEntry[] }>("/api/journal?kind=ai_sentinel&limit=30", 60_000);
  const weeklies = useApi<{ entries: JournalEntry[] }>("/api/journal?kind=ai_weekly&limit=8", 60_000);

  const weekly = latest.data?.ai_weekly;
  const radar = latest.data?.ai_radar;

  return (
    <>
      <PageHeader
        title="AI 教练"
        desc="AI 只做两件事: 把信息送到你眼前, 把数据翻译成人话 —— 永不下单、永不改参数"
        action={
          <Button variant="primary" busyLabel="通读台账中 (约1分钟)"
            onClick={async () => {
              await api.post("/api/ai/weekly-review");
              await latest.refresh();
              await weeklies.refresh();
            }}>
            立即生成周报
          </Button>
        }
      />

      {/* 周度复盘 — 主角 */}
      <Card className="mb-4"
        title={
          <span className="flex items-center gap-2">
            <ScrollText size={16} className="text-primary" aria-hidden />
            周度复盘报告
            {weekly?.day && <Badge tone="primary">{weekly.day}</Badge>}
          </span>
        }>
        {latest.loading && <Skeleton rows={5} />}
        {latest.error && <ErrorNote msg={latest.error} />}
        {!latest.loading && !weekly && (
          <Empty>
            还没有周报 —— 每周日 19:00 ET 自动生成, 或点右上角「立即生成」。
            复盘教练会通读全部台账: 归因 · 滑点 · 干预对照, 不留情面。
          </Empty>
        )}
        {weekly?.text && (
          <article className="whitespace-pre-wrap text-sm leading-relaxed text-ink">
            {weekly.text}
          </article>
        )}
      </Card>

      <div className="mb-4 grid gap-4 lg:grid-cols-2">
        {/* 事件雷达 */}
        <Card title={
          <span className="flex items-center gap-2">
            <Radar size={16} className="text-warn" aria-hidden />
            事件雷达
            {radar?.day && <Badge tone="warn">{radar.day}</Badge>}
          </span>
        }>
          {!radar && <Empty>有持仓后, 每天盘前扫描未来 3 日的已知二元事件 (FDA/诉讼/解禁/增发)。</Empty>}
          {radar?.text && (
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-dim">{radar.text}</p>
          )}
          <p className="mt-3 border-t border-line pt-2 text-[11px] text-faint">
            只汇总检索到的事实, 不预测。定期事件 (财报/FOMC/CPI) 已由硬闸自动处理。
          </p>
        </Card>

        {/* 异动哨兵 */}
        <Card title={
          <span className="flex items-center gap-2">
            <Siren size={16} className="text-down" aria-hidden />
            异动哨兵 (最近 30 条)
          </span>
        }>
          {sentinels.data && sentinels.data.entries.length === 0 && (
            <Empty>持仓单日波动超过 2×ATR 时, 哨兵自动搜新闻回答「为什么动」并发邮件。</Empty>
          )}
          <ul className="space-y-3">
            {sentinels.data?.entries.map((e) => (
              <li key={e.id} className="rounded-lg border border-line bg-raised/40 p-3">
                <div className="num mb-1 flex items-center gap-2 text-xs text-faint">
                  <span className="font-semibold text-ink">{e.symbol}</span>
                  <span>{e.day}</span>
                </div>
                <p className="text-sm leading-relaxed text-dim">{e.text}</p>
              </li>
            ))}
          </ul>
          <p className="mt-3 border-t border-line pt-2 text-[11px] text-faint">
            哨兵只解释异动, 不碰仓位 —— 止损单始终是唯一的保护机制。
          </p>
        </Card>
      </div>

      {/* 历史周报 */}
      <Card title="历史周报">
        {weeklies.data && weeklies.data.entries.length <= 1 && (
          <Empty>周报会在这里逐周归档, 四周后回看会很有意思。</Empty>
        )}
        <ul className="space-y-4">
          {weeklies.data?.entries.slice(1).map((e) => (
            <li key={e.id} className="rounded-lg border border-line bg-raised/40 p-4">
              <div className="mb-1.5 text-xs font-medium text-faint">{e.day}</div>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-dim">{e.text}</p>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
