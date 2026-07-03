"use client";

// 日志: AI 简报/复盘 + 人工笔记。

import { useState } from "react";
import { useApi } from "@/hooks/useApi";
import { api } from "@/lib/api";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader } from "@/components/ui";

interface Entry {
  id: number;
  day: string | null;
  symbol: string | null;
  kind: string;
  text: string | null;
}

const KIND: Record<string, { label: string; tone: "primary" | "up" | "neutral" | "warn" }> = {
  ai_brief: { label: "AI 盘前简报", tone: "primary" },
  ai_postmortem: { label: "AI 复盘", tone: "up" },
  human: { label: "笔记", tone: "neutral" },
  intervention: { label: "人工干预", tone: "warn" },
  ai_sentinel: { label: "异动哨兵", tone: "warn" },
  ai_radar: { label: "事件雷达", tone: "primary" },
  ai_weekly: { label: "周度复盘", tone: "up" },
};

export default function JournalPage() {
  const { data, error, refresh } = useApi<{ entries: Entry[] }>("/api/journal", 60_000);
  const [text, setText] = useState("");

  return (
    <>
      <PageHeader title="交易日志" desc="AI 顾问输出 + 你的复盘笔记 (AI 仅顾问, 永不参与下单决策)" />

      <Card title="写一条笔记" className="mb-4">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!text.trim()) return;
            await api.post("/api/journal", { text: text.trim() });
            setText("");
            await refresh();
          }}
          className="flex gap-2"
        >
          <label htmlFor="note" className="sr-only">笔记内容</label>
          <input
            id="note"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="今天的执行纪律如何? 有没有想改规则的冲动?"
            className="focus-ring min-h-[42px] flex-1 rounded-lg border border-line bg-raised px-3.5 text-sm text-ink placeholder:text-faint"
          />
          <Button variant="primary" onClick={async () => {
            if (!text.trim()) return;
            await api.post("/api/journal", { text: text.trim() });
            setText("");
            await refresh();
          }}>记录</Button>
        </form>
      </Card>

      <Card title="历史记录">
        {error && <ErrorNote msg={error} />}
        {data && data.entries.length === 0 && <Empty>暂无日志</Empty>}
        <ul className="space-y-3">
          {data?.entries.map((e) => {
            const k = KIND[e.kind] ?? KIND.human;
            return (
              <li key={e.id} className="rounded-lg border border-line bg-raised/40 p-4">
                <div className="mb-1.5 flex items-center gap-2 text-xs text-faint">
                  <Badge tone={k.tone}>{k.label}</Badge>
                  <span className="num">{e.day}</span>
                  {e.symbol && <span className="num font-medium text-dim">{e.symbol}</span>}
                </div>
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">{e.text}</p>
              </li>
            );
          })}
        </ul>
      </Card>
    </>
  );
}
