"""风控配置读取。"""
from __future__ import annotations

from typing import Any

from quant.common.config import load_fw_yaml


def load_risk_limits_dict() -> dict[str, Any]:
    return load_fw_yaml("risk_limits.yaml")
