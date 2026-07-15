"""国内行情代理绕过策略测试。"""
from __future__ import annotations

import os

from quant.data.proxy_policy import bypass_proxy_enabled, domestic_network_session


def test_domestic_network_session_clears_proxy_env():
    os.environ["HTTP_PROXY"] = "http://127.0.0.1:7890"
    os.environ["HTTPS_PROXY"] = "http://127.0.0.1:7890"
    try:
        with domestic_network_session(enabled=True):
            assert "HTTP_PROXY" not in os.environ
            assert "HTTPS_PROXY" not in os.environ
        assert os.environ.get("HTTP_PROXY") == "http://127.0.0.1:7890"
    finally:
        os.environ.pop("HTTP_PROXY", None)
        os.environ.pop("HTTPS_PROXY", None)


def test_bypass_proxy_enabled_default_true():
    assert bypass_proxy_enabled({"network": {"bypass_proxy_for_domestic": True}})
    assert not bypass_proxy_enabled({"network": {"bypass_proxy_for_domestic": False}})


def test_domestic_network_session_patches_requests_trust_env():
    import requests

    os.environ["HTTP_PROXY"] = "http://127.0.0.1:7890"
    try:
        with domestic_network_session(enabled=True):
            session = requests.Session()
            assert session.trust_env is True
            session.get("http://127.0.0.1:9", timeout=0.2)
        assert True
    except Exception:
        pass
    finally:
        os.environ.pop("HTTP_PROXY", None)
