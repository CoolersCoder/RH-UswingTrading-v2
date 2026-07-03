"""通用指数退避重试 —— 全抖动 (full jitter) + 显式延迟 (Retry-After) 支持。

设计约定:
- should_retry(exc) 决定语义: False = 立即抛出 (不可重试, 如 4xx 校验错);
  True = 按指数退避重试; float = 用该秒数作为本次延迟 (服务端 Retry-After 优先)。
- 全抖动: 延迟 = uniform(0, min(max_delay, base * 2^k)) —— 避免多个客户端
  同步重试形成雪崩 (AWS 建议的 full jitter 策略)。
- 重试只适用于幂等操作。非幂等操作 (下单 POST) 必须在调用侧做幂等校验后
  才能重试 —— 见 trading/broker.py 的 _place_idempotent。
"""

from __future__ import annotations

import logging
import random
import time
from typing import Any, Callable, Optional, Union

log = logging.getLogger("swing2.retry")


def backoff_delay(attempt: int, base_delay: float, max_delay: float,
                  rng: Callable[[], float] = random.random) -> float:
    """第 attempt 次重试 (0-based) 的全抖动延迟。"""
    return rng() * min(max_delay, base_delay * (2 ** attempt))


def retry_call(
    fn: Callable[[], Any],
    *,
    attempts: int = 4,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    should_retry: Optional[Callable[[Exception], Union[bool, float]]] = None,
    sleep: Callable[[float], None] = time.sleep,
    label: str = "",
) -> Any:
    """执行 fn(); 失败时按 should_retry 判定重试, 指数退避 + 全抖动。

    attempts 是总尝试次数 (含首次)。默认对任何异常重试。
    """
    last: Optional[Exception] = None
    for k in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — 由 should_retry 归类
            last = exc
            verdict: Union[bool, float] = True if should_retry is None else should_retry(exc)
            if verdict is False or k == attempts - 1:
                raise
            delay = float(verdict) if isinstance(verdict, (int, float)) and verdict is not True \
                else backoff_delay(k, base_delay, max_delay)
            log.warning("%s attempt %d/%d failed (%s), retrying in %.1fs",
                        label or getattr(fn, "__name__", "call"), k + 1, attempts, exc, delay)
            sleep(delay)
    raise last  # pragma: no cover — 循环内必 return 或 raise
