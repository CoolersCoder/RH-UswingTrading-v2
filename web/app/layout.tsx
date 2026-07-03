import type { Metadata } from "next";
import "./globals.css";
import Nav from "@/components/Nav";

export const metadata: Metadata = {
  title: "RH Swing v2 — 波段交易终端",
  description: "波段交易 v2: 纸面验证 · 分批止盈 · 风控优先",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>
        <div className="flex min-h-dvh">
          <Nav />
          <main className="min-w-0 flex-1 px-4 py-6 md:px-8 lg:px-10">
            <div className="mx-auto max-w-6xl">{children}</div>
          </main>
        </div>
      </body>
    </html>
  );
}
