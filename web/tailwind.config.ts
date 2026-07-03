import type { Config } from "tailwindcss";

// 设计令牌 (ui-ux-pro-max: Dark OLED 金融终端) — 语义色一处定义, 组件禁止裸 hex
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "#0B0F17",          // 页面底
        surface: "#111826",     // 卡片面
        raised: "#18202F",      // 悬浮面/输入框
        line: "#1F2A3C",        // 边框分隔
        ink: "#E6EDF7",         // 主文字
        dim: "#8CA0B8",         // 次文字
        faint: "#5A6B82",       // 弱文字
        primary: "#3B82F6",     // 数据蓝
        accent: "#D97706",      // 琥珀强调 (CTA/警示)
        up: "#2EBD85",          // 涨/盈利
        down: "#F6465D",        // 跌/亏损
        warn: "#F59E0B",
      },
      fontFamily: {
        sans: ["Inter", "PingFang SC", "Microsoft YaHei", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "SF Mono", "Menlo", "monospace"],
      },
    },
  },
  plugins: [],
};
export default config;
