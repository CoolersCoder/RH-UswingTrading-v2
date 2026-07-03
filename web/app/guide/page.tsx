"use client";

// 读懂这个系统 — 零经验新手的第一课。策略人话版 + 术语表 + 心理准备。

import { Card, PageHeader } from "@/components/ui";
import { GLOSSARY } from "@/components/Term";

const STEPS = [
  {
    t: "① 先看大盘, 再看个股",
    d: "每天开盘前系统看 SPY: 站上 200 日均线且机构没在出货 → 正常出击; 有出货迹象 → 仓位减半只做回调; 破 200 日线 → 空仓等待。空仓不是系统坏了, 是它在替你管住手。",
  },
  {
    t: "② 三种买点, 只做多",
    d: "回踩均线 (强势股健康歇脚)、放量突破 (真金白银推动的新高)、超跌反弹 (好股票被错杀)。每天最多买 3 只, 每个行业最多 2 只, 和现有持仓太相似 (相关性>0.7) 的不买, 5 天内出财报的不碰。",
  },
  {
    t: "③ 买多少: 先定亏多少",
    d: "每笔交易最多亏账户的 0.6%。例: 10 万账户 → 单笔最多亏 $600。$100 买入止损 $97, 每股风险 $3 → 买 200 股。止损是按股价波动幅度 (ATR) 放的, 不是拍脑袋。",
  },
  {
    t: "④ 卖出全自动: 梯子",
    d: "成交同时挂好: 止损单(保命) + 半仓 +0.75R 止盈单(落袋)。第一目标到了 → 半仓变现金, 剩余止损抬到成本价 (这单死不了了), 目标改 +2R。第 5 天还没走完 → 收盘强制离场。",
  },
  {
    t: "⑤ 你的工作只有一件事",
    d: "别碰它。系统每 5 分钟自检一次 (止损单在不在、要不要熔断), 出问题会发邮件。你要做的是每晚看一眼首页那句话, 四周后看记分卡说话。",
  },
];

const FAQS = [
  {
    q: "系统好几天没交易, 坏了吗?",
    a: "大概率是大盘状态门在挡 (看今日页的状态徽章)。没有信号就不交易, 这正是它比人强的地方。",
  },
  {
    q: "连亏三天了, 要不要改参数?",
    a: "不要。0.6% 单笔风险下连亏三天 ≈ -1.8%, 在设计承受范围内。参数改动只在四周复盘时讨论 —— 每个被回测证伪的想法都是在连亏后复活的。",
  },
  {
    q: "为什么赚的时候只赚一点点?",
    a: "半仓在 +0.75R 就落袋是「每天有进账」的代价 —— 牺牲单笔上限换取落袋频率。这是回测选出来的权衡, 不是 bug。",
  },
  {
    q: "手动平仓/停机会怎样?",
    a: "可以, 但每次干预都会记录在日志里 (标黄的「人工干预」)。四周后拿数据对照: 你的手比系统强吗? 大多数人的答案是否。",
  },
  {
    q: "什么时候可以上真钱?",
    a: "权益页记分卡 6 项全绿 (≥20 交易日 / ≥30 笔 / 胜率≥55% / PF≥1.3 / 绿日率≥60% / 回撤≤6%)。有一项不达标都不讨论实盘。纸面成交偏乐观, 达标线要明显跑赢才算数。",
  },
];

export default function GuidePage() {
  return (
    <>
      <PageHeader title="读懂这个系统" desc="给零经验波段选手的第一课 — 5 分钟读完, 四周内别改任何东西" />

      <Card title="它是怎么帮你赚钱 (和不亏大钱) 的" className="mb-4">
        <ol className="space-y-4">
          {STEPS.map((s) => (
            <li key={s.t}>
              <div className="text-sm font-semibold text-ink">{s.t}</div>
              <p className="mt-1 text-sm leading-relaxed text-dim">{s.d}</p>
            </li>
          ))}
        </ol>
      </Card>

      <Card title="术语表 (页面上带虚线的词, 悬停也能看)" className="mb-4">
        <dl className="grid gap-3 sm:grid-cols-2">
          {Object.values(GLOSSARY).map((g) => (
            <div key={g.name} className="rounded-lg border border-line bg-raised/40 p-3.5">
              <dt className="text-sm font-semibold text-ink">{g.name}</dt>
              <dd className="mt-1 text-xs leading-relaxed text-dim">{g.plain}</dd>
            </div>
          ))}
        </dl>
      </Card>

      <Card title="新手最常见的五个问题">
        <ul className="space-y-4">
          {FAQS.map((f) => (
            <li key={f.q}>
              <div className="text-sm font-medium text-ink">{f.q}</div>
              <p className="mt-1 text-sm leading-relaxed text-dim">{f.a}</p>
            </li>
          ))}
        </ul>
        <p className="mt-5 border-t border-line pt-4 text-xs leading-relaxed text-faint">
          诚实声明: 回测显示这套策略的优势真实但很薄 (零成本毛期望 +0.039R)。
          它承诺的是纪律和小亏, 不是暴富。四周纸面测试的记分卡是唯一裁判。
        </p>
      </Card>
    </>
  );
}
