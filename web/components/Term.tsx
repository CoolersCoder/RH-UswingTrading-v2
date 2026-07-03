"use client";

// 术语解释层 — 零经验友好: 关键行话都能悬停/长按看到一句人话。

import { ReactNode } from "react";

export const GLOSSARY: Record<string, { name: string; plain: string }> = {
  R: {
    name: "R (风险单位)",
    plain: "1R = 这笔交易你入场前就决定「亏到这里就走人」的那笔钱。赚 2R = 赚了止损额的两倍。用 R 记账让每笔交易可比。",
  },
  T1: {
    name: "T1 (第一目标)",
    plain: "+0.75R 的第一止盈位: 到价自动卖出一半仓位落袋, 同时把剩余仓位的止损抬到成本价 —— 这单从此最差保本。",
  },
  T2: {
    name: "T2 (第二目标)",
    plain: "+2R 的第二止盈位: 剩余仓位的目标价, 到价全部落袋。",
  },
  ladder: {
    name: "梯子 (分批止盈)",
    plain: "入场 → 半仓在 T1 落袋+止损抬到保本 → 余仓奔 T2 → 5 个交易日没到就时间止损离场。",
  },
  stop: {
    name: "止损单 (GTC)",
    plain: "挂在券商服务器上的自动卖出单, 跌到价就成交, 电脑关了也有效 (GTC = 撤销前一直有效)。",
  },
  timeStop: {
    name: "时间止损",
    plain: "持仓第 5 个交易日收盘前强制离场 —— 不涨不跌的仓位占着资金就是亏, 换下一个机会。",
  },
  regime: {
    name: "大盘状态门",
    plain: "先看大盘再做个股: SPY 在 200 日均线上方才做多; 机构出货迹象多就减半仓位; 破 200 日线就空仓等。",
  },
  pf: {
    name: "盈利因子 (PF)",
    plain: "总盈利 ÷ 总亏损。1.0 = 打平, 1.3 = 每亏 1 元同期赚回 1.3 元。",
  },
  expectancy: {
    name: "期望 (R/笔)",
    plain: "平均每笔交易赚几个 R。+0.05R 意思是平均每冒 1 份险赚 0.05 份 —— 靠量堆出收益。",
  },
  maxdd: {
    name: "最大回撤",
    plain: "账户从最高点回落的最大幅度。它决定你拿不拿得住 —— 收益是别人的, 回撤是自己的。",
  },
  greenday: {
    name: "绿日率",
    plain: "有实打实现金落袋 (已实现盈利 > 0) 的交易日占比。浮盈不算 —— 卖出才是真的。",
  },
  breaker: {
    name: "熔断",
    plain: "当日亏 2% 自动禁止新开仓 (软); 亏 3.5% 撤掉所有买单并锁定 (硬)。存量止损单照常工作, 不恐慌甩卖。",
  },
  corr: {
    name: "相关性",
    plain: "两只股票同涨同跌的程度 (-1 到 1)。持仓相关性太高 = 名义上 8 注实际 1 注, 一条坏消息全军覆没。",
  },
  beta: {
    name: "组合 Beta",
    plain: "组合对大盘的敏感度。1.0 = 跟着 SPY 同幅波动; 1.5 = 大盘跌 1% 你大概跌 1.5%。",
  },
};

export default function Term({ k, children }: { k: keyof typeof GLOSSARY; children?: ReactNode }) {
  const g = GLOSSARY[k];
  if (!g) return <>{children ?? k}</>;
  return (
    <abbr
      title={`${g.name}: ${g.plain}`}
      aria-label={`${g.name}: ${g.plain}`}
      className="cursor-help no-underline decoration-dotted underline-offset-4 hover:underline"
    >
      {children ?? g.name}
    </abbr>
  );
}
