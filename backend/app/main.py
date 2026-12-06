"""RH-Swingtrading-v2 后端入口 —— 单进程 FastAPI (:8500)。

一个进程承载: screener + 风控 + 下单 + 梯子监控 + APScheduler。
（v1 的 api/engine 双服务拆分导致过双监控器打架事故, v2 刻意单体。）

生产就绪层 (本文件职责):
- 启动配置安全校验 (config.assert_production_safe, 致命组合拒绝启动)
- request-id + 耗时的访问日志中间件
- 全局异常兜底 (未捕获异常 → 结构化 500 + 完整堆栈日志, 绝不裸 traceback 给客户端)
- 深度健康检查 /healthz (db/scheduler/broker/version)
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import config
from .core import db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("swing2")
access_log = logging.getLogger("swing2.access")


@asynccontextmanager
async def lifespan(app: FastAPI):
    for warning in config.assert_production_safe():
        log.warning("CONFIG WARNING: %s", warning)
    db.init_db()
    from .services import scheduler

    scheduler.start()
    log.info("swing2 %s up, db=%s paper=%s mode=%s",
             config.VERSION, config.DB_PATH, config.is_paper(), config.TRADE_MODE)
    yield
    scheduler.shutdown()


app = FastAPI(title="RH-Swingtrading-v2", version=config.VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def access_logging(request: Request, call_next):
    """request-id + 耗时。健康探测不刷日志。"""
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:8]
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        # 全局兜底: 未捕获异常 → 结构化 500, 堆栈进日志 (带 request-id 可追溯)
        log.exception("unhandled error rid=%s %s %s", rid, request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "internal error", "request_id": rid},
            headers={"x-request-id": rid},
        )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    response.headers["x-request-id"] = rid
    if request.url.path != "/healthz":
        access_log.info("%s %s %s %d %.0fms", rid, request.method,
                        request.url.path, response.status_code, elapsed_ms)
    return response


def require_token(request: Request) -> None:
    """Bearer 鉴权。SWING2_API_TOKEN 未配置时跳过（本机开发）。"""
    if not config.API_TOKEN:
        return
    auth = request.headers.get("authorization", "")
    if auth != f"Bearer {config.API_TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/healthz")
def healthz() -> dict:
    """深度健康检查: 进程活着 ≠ 系统健康。"""
    from .services import scheduler
    from .trading.broker import get_broker

    checks: dict = {}
    ok = True
    try:
        db.query_one("SELECT 1")
        checks["db"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["db"] = f"error: {exc}"
        ok = False
    jobs = scheduler.jobs_status()
    checks["scheduler_jobs"] = len(jobs)
    if not jobs:
        checks["scheduler"] = "no jobs (starting?)"
    checks["broker_configured"] = get_broker().configured
    return {
        "service": "swing2",
        "ok": ok,
        "version": config.VERSION,
        "paper": config.is_paper(),
        "mode": config.TRADE_MODE,
        **checks,
    }


from .routers import admin, ai, backtest, journal, orders, plan, positions, reports, risk, sentiment, watchlist, earnings as earnings_router  # noqa: E402

_PROTECTED = dict(dependencies=[Depends(require_token)])
app.include_router(plan.router, prefix="/api", **_PROTECTED)
app.include_router(positions.router, prefix="/api", **_PROTECTED)
app.include_router(orders.router, prefix="/api", **_PROTECTED)
app.include_router(risk.router, prefix="/api", **_PROTECTED)
app.include_router(reports.router, prefix="/api", **_PROTECTED)
app.include_router(backtest.router, prefix="/api", **_PROTECTED)
app.include_router(journal.router, prefix="/api", **_PROTECTED)
app.include_router(admin.router, prefix="/api", **_PROTECTED)
app.include_router(ai.router, prefix="/api", **_PROTECTED)
app.include_router(watchlist.router, prefix="/api", **_PROTECTED)
app.include_router(sentiment.router, prefix="/api", **_PROTECTED)
app.include_router(earnings_router.router, prefix="/api", **_PROTECTED)
