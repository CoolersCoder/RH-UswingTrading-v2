"""RH-Swingtrading-v2 后端入口 —— 单进程 FastAPI (:8500)。

一个进程承载: screener + 风控 + 下单 + 梯子监控 + APScheduler。
（v1 的 api/engine 双服务拆分导致过双监控器打架事故, v2 刻意单体。）
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from . import config, db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("swing2")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    from . import scheduler

    scheduler.start()
    log.info("swing2 backend up, db=%s paper=%s mode=%s", config.DB_PATH, config.is_paper(), config.TRADE_MODE)
    yield
    scheduler.shutdown()


app = FastAPI(title="RH-Swingtrading-v2", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_token(request: Request) -> None:
    """Bearer 鉴权。SWING2_API_TOKEN 未配置时跳过（本机开发）。"""
    if not config.API_TOKEN:
        return
    auth = request.headers.get("authorization", "")
    if auth != f"Bearer {config.API_TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/healthz")
def healthz() -> dict:
    return {"service": "swing2", "ok": True, "paper": config.is_paper(), "mode": config.TRADE_MODE}


from .routers import admin, backtest, journal, orders, plan, positions, reports, risk  # noqa: E402

_PROTECTED = dict(dependencies=[Depends(require_token)])
app.include_router(plan.router, prefix="/api", **_PROTECTED)
app.include_router(positions.router, prefix="/api", **_PROTECTED)
app.include_router(orders.router, prefix="/api", **_PROTECTED)
app.include_router(risk.router, prefix="/api", **_PROTECTED)
app.include_router(reports.router, prefix="/api", **_PROTECTED)
app.include_router(backtest.router, prefix="/api", **_PROTECTED)
app.include_router(journal.router, prefix="/api", **_PROTECTED)
app.include_router(admin.router, prefix="/api", **_PROTECTED)
