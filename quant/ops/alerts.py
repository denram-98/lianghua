"""告警通道：Webhook（企业微信 / 钉钉 / 通用 JSON）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

logger = logging.getLogger(__name__)


def get_webhook_url(env_name: str = "ALERT_WEBHOOK_URL") -> Optional[str]:
    url = os.environ.get(env_name, "").strip()
    return url or None


def format_monitor_alert_text(
    *,
    alerts: list[str],
    nav: float,
    intraday_drawdown: float,
    timestamp: str,
    title: str = "量化盘中告警",
) -> str:
    header = (
        f"**{title}**\n"
        f"{timestamp} · NAV {nav:.4f} · 回撤 {intraday_drawdown:.2%} · {len(alerts)} 条"
    )
    if not alerts:
        return header
    return header + "\n" + "\n".join(f"- {a}" for a in alerts)


def build_monitor_webhook_body(
    *,
    alerts: list[str],
    nav: float,
    intraday_drawdown: float,
    timestamp: str,
    title: str = "量化盘中告警",
) -> dict[str, Any]:
    return {
        "time": timestamp,
        "nav": round(nav, 4),
        "drawdown": f"{intraday_drawdown:.2%}",
        "count": len(alerts),
        "alerts": alerts,
        "text": format_monitor_alert_text(
            alerts=alerts,
            nav=nav,
            intraday_drawdown=intraday_drawdown,
            timestamp=timestamp,
            title=title,
        ),
    }


def _apply_dingtalk_sign(url: str, secret: str) -> str:
    timestamp = str(round(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    sign = urllib.parse.quote_plus(
        base64.b64encode(
            hmac.new(
                secret.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                digestmod=hashlib.sha256,
            ).digest()
        )
    )
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}timestamp={timestamp}&sign={sign}"


def _build_payload(title: str, body: dict[str, Any], fmt: str) -> dict[str, Any]:
    text = body.get("text")
    if fmt == "wecom":
        content = text if isinstance(text, str) and text.strip() else (
            f"**{title}**\n```json\n{json.dumps(body, ensure_ascii=False, indent=2)}\n```"
        )
        return {
            "msgtype": "markdown",
            "markdown": {"content": content},
        }
    if fmt == "dingtalk":
        content = text if isinstance(text, str) and text.strip() else json.dumps(
            body, ensure_ascii=False
        )
        return {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"### {title}\n\n{content}",
            },
        }
    return {"title": title, **body}


def send_webhook_detail(
    url: str,
    title: str,
    body: dict[str, Any],
    *,
    fmt: str = "generic",
) -> dict[str, Any]:
    """发送 Webhook，并解析企微/钉钉响应体中的 errcode。"""
    request_url = url
    if fmt == "dingtalk":
        secret = os.environ.get("DINGTALK_SECRET", "").strip()
        if secret:
            request_url = _apply_dingtalk_sign(url, secret)

    payload = _build_payload(title, body, fmt)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        request_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "status": None,
            "errcode": None,
            "errmsg": str(exc),
            "raw": "",
        }

    if not (200 <= status < 300):
        return {
            "ok": False,
            "status": status,
            "errcode": None,
            "errmsg": f"HTTP {status}",
            "raw": raw,
        }

    errcode: int | None = None
    errmsg = ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            errcode = parsed.get("errcode")
            errmsg = str(parsed.get("errmsg", ""))
    except json.JSONDecodeError:
        parsed = None

    if errcode not in (None, 0):
        return {
            "ok": False,
            "status": status,
            "errcode": errcode,
            "errmsg": errmsg,
            "raw": raw,
        }

    return {
        "ok": True,
        "status": status,
        "errcode": errcode if errcode is not None else 0,
        "errmsg": errmsg or "ok",
        "raw": raw,
    }


def send_webhook(
    url: str,
    title: str,
    body: dict[str, Any],
    *,
    fmt: str = "generic",
) -> bool:
    result = send_webhook_detail(url, title, body, fmt=fmt)
    if not result["ok"]:
        logger.warning(
            "Webhook 发送失败 fmt=%s errcode=%s errmsg=%s raw=%s",
            fmt,
            result.get("errcode"),
            result.get("errmsg"),
            result.get("raw"),
        )
    return bool(result["ok"])
