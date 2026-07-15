"""Tushare API 统一入口（Token 与 pro_api 懒加载）。"""
from __future__ import annotations

import logging
import time
from typing import Optional

from quant.data.fetchers.tushare_source import resolve_tushare_token

logger = logging.getLogger(__name__)

_gateway: Optional["TushareGateway"] = None


class TushareGateway:
    """全项目共用的 Tushare Pro 客户端（含简单限速）。"""

    def __init__(
        self,
        token: Optional[str] = None,
        *,
        rate_limit_per_minute: int = 80,
    ):
        self.token = resolve_tushare_token(token)
        self.rate_limit_per_minute = rate_limit_per_minute
        self._api: object | None = None
        self._call_count = 0
        self._minute_start: float | None = None
        if self.token:
            self._init_api()

    def _init_api(self) -> None:
        try:
            import tushare as ts

            ts.set_token(self.token)
            self._api = ts.pro_api()
            logger.debug("TushareGateway API 已初始化")
        except Exception as e:
            logger.warning("TushareGateway 初始化失败: %s", e)
            self._api = None

    @property
    def available(self) -> bool:
        return self._api is not None

    @property
    def api(self) -> object | None:
        return self._api

    def throttle(self) -> None:
        now = time.time()
        if self._minute_start is None or now - self._minute_start >= 60:
            self._minute_start = now
            self._call_count = 0
        if self._call_count >= self.rate_limit_per_minute:
            wait = max(0.0, 60 - (now - self._minute_start)) + 1.0
            logger.warning("TushareGateway 触达速率上限，等待 %.1fs", wait)
            time.sleep(wait)
            self._minute_start = time.time()
            self._call_count = 0
        self._call_count += 1


def get_tushare_gateway(token: Optional[str] = None) -> TushareGateway:
    global _gateway
    if _gateway is None or (token and token != _gateway.token):
        _gateway = TushareGateway(token=token)
    return _gateway
