# RH-Swingtrading-v2

美股波段交易系统 v2 —— **纸面验证优先 · 分批止盈梯子 · 服务端风控唯一闸门**。

FastAPI 后端 (:8500) + Next.js 前端 (:8501) + SQLite。券商 Alpaca (paper)。

```bash
./run.sh   # 启动;  首次部署见 docs/runbook.md
```

- 📚 **文档索引**: [docs/INDEX.md](docs/INDEX.md)
- 🤖 **Agent 上手**: [CLAUDE.md](CLAUDE.md)
- 📈 **策略与回测结论**: [docs/strategy.md](docs/strategy.md)
- 🧭 **设计决策 (三个旧项目的教训)**: [docs/decisions.md](docs/decisions.md)

> ⚠️ 免责声明: 本系统为个人自用研究工具。历史回测与纸面模拟均不构成收益承诺;
> Phase 1 回测的诚实结论是信号优势极薄 (见 strategy.md), 实盘决策必须以
> 前向纸面记分卡为准。
