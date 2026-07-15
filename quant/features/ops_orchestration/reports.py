"""报告输出路径。"""
from __future__ import annotations

from pathlib import Path

from quant.common.config import PROFILE_OPS, get_profile_root


def get_reports_dir(profile: str = PROFILE_OPS) -> Path:
    return get_profile_root(profile) / "reports"


def ensure_report_dir(*parts: str, profile: str = PROFILE_OPS) -> Path:
    path = get_reports_dir(profile).joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path
