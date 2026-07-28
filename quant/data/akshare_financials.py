"""AkShare/东方财富财务指标 Adapter。"""
from __future__ import annotations

import logging
import time

import pandas as pd

from .codes import normalize_stock_code, to_tushare_code

logger = logging.getLogger(__name__)

_COL_MAP = {
    "ROEJQ": "roe",
    "ZZCJLL": "roa",
    "XSMLL": "gross_margin",
    "XSJLL": "net_margin",
    "EPSJB": "eps",
    "PARENTNETPROFITTZ": "profit_yoy",
    "TOTALOPERATEREVETZ": "revenue_yoy",
}


def fetch_akshare_financial_panel(
    codes: list[str],
    *,
    start_date: str,
    request_interval_seconds: float = 0.05,
    max_retries: int = 5,
) -> pd.DataFrame:
    """获取多只股票按报告期财务指标，输出统一 panel 契约。"""
    try:
        import akshare as ak
    except ImportError as exc:
        raise RuntimeError("未安装 akshare") from exc

    start = pd.Timestamp(start_date)
    frames: list[pd.DataFrame] = []
    total = len(codes)
    for index, raw_code in enumerate(codes, 1):
        code = normalize_stock_code(raw_code)
        raw = None
        last_error: Exception | None = None
        for attempt in range(1, max(1, int(max_retries)) + 1):
            try:
                raw = ak.stock_financial_analysis_indicator_em(
                    symbol=to_tushare_code(code), indicator="按报告期"
                )
                if raw is not None and not raw.empty:
                    break
            except Exception as exc:
                last_error = exc
            if attempt < max_retries:
                time.sleep(min(8.0, float(2 ** (attempt - 1))))
        if raw is None or raw.empty:
            logger.warning(
                "[%d/%d] %s AkShare 财务失败（重试 %d 次）: %s",
                index,
                total,
                code,
                max_retries,
                last_error or "返回空",
            )
            continue
        out = pd.DataFrame(
            {
                "code": code,
                "end_date": pd.to_datetime(raw.get("REPORT_DATE"), errors="coerce"),
            }
        )
        notice = pd.to_datetime(raw.get("NOTICE_DATE"), errors="coerce")
        update = pd.to_datetime(raw.get("UPDATE_DATE"), errors="coerce")
        # 东方财富历史接口返回当前修订值；使用较晚日期可避免把修订值回填到原公告日。
        out["ann_date"] = pd.concat([notice, update], axis=1).max(axis=1)
        for src, dst in _COL_MAP.items():
            out[dst] = pd.to_numeric(raw.get(src), errors="coerce")
        out = out[out["end_date"] >= start]
        if not out.empty:
            frames.append(out)
        if index % 50 == 0:
            logger.info("AkShare 财务进度 %d/%d", index, total)
        if request_interval_seconds > 0:
            time.sleep(request_interval_seconds)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)
