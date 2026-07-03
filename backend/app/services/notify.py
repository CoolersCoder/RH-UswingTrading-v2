"""邮件告警 (SMTP)。未配置时降级为日志, 绝不因通知失败阻塞交易路径。"""

from __future__ import annotations

import logging
import smtplib
from email.mime.text import MIMEText

from .. import config
from ..core.retrying import retry_call

log = logging.getLogger("swing2.notify")


def alert(body: str, subject: str = "swing2 告警") -> bool:
    log.warning("ALERT: %s — %s", subject, body)
    if not (config.NOTIFY_SMTP_HOST and config.NOTIFY_EMAIL_TO):
        return False
    def _send() -> None:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = config.NOTIFY_EMAIL_FROM or config.NOTIFY_SMTP_USER
        msg["To"] = config.NOTIFY_EMAIL_TO
        with smtplib.SMTP(config.NOTIFY_SMTP_HOST, config.NOTIFY_SMTP_PORT, timeout=15) as s:
            s.starttls()
            if config.NOTIFY_SMTP_USER:
                s.login(config.NOTIFY_SMTP_USER, config.NOTIFY_SMTP_PASS)
            s.send_message(msg)

    try:
        retry_call(_send, attempts=2, base_delay=3.0, max_delay=6.0, label="smtp")
        return True
    except Exception as exc:  # noqa: BLE001 — 通知失败绝不影响交易
        log.error("smtp alert failed: %s", exc)
        return False
