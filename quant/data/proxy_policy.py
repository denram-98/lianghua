"""国内行情网络策略：拉取 A 股数据时临时不走系统/环境代理。"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

logger = logging.getLogger(__name__)

_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
_NO_PROXY_KEYS = ("NO_PROXY", "no_proxy")
_DIRECT_NO_PROXY = "*"


@dataclass
class _HttpPatches:
    session_request: Callable[..., Any]
    getproxies: Callable[[], dict[str, str]]


def bypass_proxy_enabled(cfg: dict | None = None) -> bool:
    if cfg is None:
        from quant.common.config import load_data_config

        cfg = load_data_config()
    network = cfg.get("network") or {}
    return bool(network.get("bypass_proxy_for_domestic", True))


def _install_direct_http_patches() -> _HttpPatches:
    import requests
    import urllib.request as urllib_request

    original_request = requests.Session.request

    def patched_request(self, method, url, **kwargs):
        kwargs.setdefault("proxies", {"http": None, "https": None})
        prev_trust = self.trust_env
        self.trust_env = False
        try:
            return original_request(self, method, url, **kwargs)
        finally:
            self.trust_env = prev_trust

    requests.Session.request = patched_request  # type: ignore[method-assign]

    original_getproxies = urllib_request.getproxies
    urllib_request.getproxies = lambda: {}

    return _HttpPatches(
        session_request=original_request,
        getproxies=original_getproxies,
    )


def _restore_direct_http_patches(patches: _HttpPatches) -> None:
    import requests
    import urllib.request as urllib_request

    requests.Session.request = patches.session_request  # type: ignore[method-assign]
    urllib_request.getproxies = patches.getproxies


@contextmanager
def domestic_network_session(*, enabled: bool = True) -> Iterator[None]:
    """临时禁用代理：清环境变量 + NO_PROXY=* + 补丁 requests/urllib。"""
    if not enabled:
        yield
        return

    saved_proxy = {key: os.environ.get(key) for key in _PROXY_ENV_KEYS}
    saved_no_proxy = {key: os.environ.get(key) for key in _NO_PROXY_KEYS}
    had_proxy = any(saved_proxy.values()) or any(saved_no_proxy.values())
    patches = _install_direct_http_patches()
    try:
        for key in _PROXY_ENV_KEYS:
            os.environ.pop(key, None)
        for key in _NO_PROXY_KEYS:
            os.environ[key] = _DIRECT_NO_PROXY
        if had_proxy:
            logger.debug("国内行情直连：已临时禁用系统/环境代理")
        yield
    finally:
        _restore_direct_http_patches(patches)
        for key, value in saved_proxy.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for key, value in saved_no_proxy.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def direct_requests_kwargs() -> dict[str, Any]:
    return {"proxies": {"http": None, "https": None}}
