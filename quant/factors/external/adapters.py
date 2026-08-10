"""首批外部候选因子的本地、纯计算适配器。

实现根据公开论文公式独立编写，并与固定版本的 Vibe-Trading 输出口径
对齐。适配器不读取文件、不访问网络、不改变股票池，只接受 AlphaZoo
提供的权威长表并返回完整的 date/code/value 矩阵。
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

import numpy as np
import pandas as pd

from .context import PIT_MEMBERSHIP_COLUMN
from .corr_rewire import academic_corr_rewire

CandidateCalculator = Callable[
    [pd.DataFrame, Mapping[str, Any]],
    pd.DataFrame,
]


def _positive_window(parameters: Mapping[str, Any]) -> int:
    window = int(parameters["window"])
    if window <= 0:
        raise ValueError("window 必须为正整数")
    return window


def _safe_divide(
    numerator: pd.Series,
    denominator: pd.Series,
) -> pd.Series:
    valid = denominator.notna() & denominator.ne(0)
    result = numerator.div(denominator.where(valid))
    return result.replace([np.inf, -np.inf], np.nan)


def _cross_sectional_sample_zscore(
    frame: pd.DataFrame,
    raw: pd.Series,
) -> pd.DataFrame:
    """仅在同日 PIT 成分股中做样本标准差 z-score，不做缩尾。"""
    if PIT_MEMBERSHIP_COLUMN not in frame.columns:
        raise ValueError(f"缺少 PIT 上下文列 {PIT_MEMBERSHIP_COLUMN}")
    if not pd.api.types.is_bool_dtype(frame[PIT_MEMBERSHIP_COLUMN]):
        raise ValueError(f"{PIT_MEMBERSHIP_COLUMN} 必须是布尔列")
    work = frame[["date", "code", PIT_MEMBERSHIP_COLUMN]].copy()
    work["raw"] = pd.to_numeric(raw, errors="coerce").where(
        work[PIT_MEMBERSHIP_COLUMN]
    )
    grouped = work.groupby("date")["raw"]
    mean = grouped.transform("mean")
    std = grouped.transform(lambda values: values.std(ddof=1))
    work["value"] = (work["raw"] - mean).div(std.where(std > 0))
    work["value"] = work["value"].replace([np.inf, -np.inf], np.nan)
    return work[["date", "code", "value"]]


def academic_high52w(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """当前收盘价与过去 N 日最高收盘价之比的截面 z-score。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    trailing_high = work.groupby("code")["close"].transform(
        lambda values: values.rolling(
            window=window,
            min_periods=window,
        ).max()
    )
    ratio = _safe_divide(work["close"], trailing_high)
    return _cross_sectional_sample_zscore(work, ratio)


def academic_illiq(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """Amihud 非流动性：N日平均 |收益|/成交额 的截面 z-score。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    previous = work.groupby("code")["close"].shift(1)
    daily_return = _safe_divide(work["close"] - previous, previous)
    dollar_volume = work["close"] * work["volume"]
    daily_illiq = _safe_divide(daily_return.abs(), dollar_volume)
    raw = daily_illiq.groupby(work["code"]).transform(
        lambda values: values.rolling(
            window=window,
            min_periods=window,
        ).mean()
    )
    return _cross_sectional_sample_zscore(work, raw)


def academic_strev(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """过去 N 日简单收益取负后的截面 z-score。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    previous = work.groupby("code")["close"].shift(window)
    raw = -_safe_divide(work["close"] - previous, previous)
    return _cross_sectional_sample_zscore(work, raw)


def vibe_long_term_reversal(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """固定 Vibe academic_hml 表达式的诚实名称：负 N 日价格收益。

    这不是账面市值比 HML。单独命名可防止上游文件名把量价代理误写成
    经典价值因子。
    """
    return academic_strev(prices, parameters)


def qlib_kmid2(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """Qlib KMID2 原始 K 线实体比率，再做同日 PIT 截面标准化。"""
    if parameters:
        raise ValueError("qlib_kmid2 不接受可变参数")
    work = prices.sort_values(["code", "date"]).copy()
    raw = (work["close"] - work["open"]).div(
        work["high"] - work["low"] + 1e-12
    )
    raw = raw.replace([np.inf, -np.inf], np.nan)
    return _cross_sectional_sample_zscore(work, raw)


def qlib_rsv20(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """Qlib RSV：收盘价在过去 N 日高低区间的位置，再做 PIT 标准化。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    trailing_low = work.groupby("code")["low"].transform(
        lambda values: values.rolling(
            window=window,
            min_periods=window,
        ).min()
    )
    trailing_high = work.groupby("code")["high"].transform(
        lambda values: values.rolling(
            window=window,
            min_periods=window,
        ).max()
    )
    raw = (work["close"] - trailing_low).div(
        trailing_high - trailing_low + 1e-12
    )
    raw = raw.replace([np.inf, -np.inf], np.nan)
    return _cross_sectional_sample_zscore(work, raw)


def academic_retskew(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """过去 N 日简单收益样本偏度取负后的截面 z-score。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    previous = work.groupby("code")["close"].shift(1)
    daily_return = _safe_divide(work["close"] - previous, previous)
    trailing_skew = daily_return.groupby(work["code"]).transform(
        lambda values: values.rolling(
            window=window,
            min_periods=window,
        ).skew()
    )
    return _cross_sectional_sample_zscore(work, -trailing_skew)


def vibe_inverse_volume_growth(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """负的对数平均成交量变化，再按同日 PIT 成分股标准化。"""
    mean_window = int(parameters["mean_window"])
    change_lag = int(parameters["change_lag"])
    if mean_window <= 0 or change_lag <= 0:
        raise ValueError("mean_window/change_lag 必须为正整数")
    work = prices.sort_values(["code", "date"]).copy()
    average_volume = work.groupby("code")["volume"].transform(
        lambda values: values.rolling(
            window=mean_window,
            min_periods=mean_window,
        ).mean()
    )
    log_average_volume = np.log(average_volume + 1.0)
    previous = log_average_volume.groupby(work["code"]).shift(change_lag)
    raw = -(log_average_volume - previous)
    return _cross_sectional_sample_zscore(work, raw)


def academic_bab(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """PIT 等权市场收益下的负滚动 beta 截面 z-score。"""
    window = _positive_window(parameters)
    work = prices.sort_values(["code", "date"]).copy()
    if not pd.api.types.is_bool_dtype(work[PIT_MEMBERSHIP_COLUMN]):
        raise ValueError(f"{PIT_MEMBERSHIP_COLUMN} 必须是布尔列")
    previous = work.groupby("code")["close"].shift(1)
    work["stock_return"] = _safe_divide(
        work["close"] - previous,
        previous,
    )
    eligible_return = work["stock_return"].where(
        work[PIT_MEMBERSHIP_COLUMN]
    )
    market_return = eligible_return.groupby(work["date"]).mean()
    work["market_return"] = work["date"].map(market_return)

    def rolling_beta(group: pd.DataFrame) -> pd.Series:
        covariance = group["stock_return"].rolling(
            window=window,
            min_periods=window,
        ).cov(group["market_return"])
        market_variance = group["market_return"].rolling(
            window=window,
            min_periods=window,
        ).var(ddof=1)
        return _safe_divide(covariance, market_variance)

    beta = (
        work.groupby("code", group_keys=False)
        .apply(rolling_beta, include_groups=False)
        .reindex(work.index)
    )
    eligible_beta = (-beta).where(work[PIT_MEMBERSHIP_COLUMN])
    return _cross_sectional_sample_zscore(work, eligible_beta)


ADAPTERS: dict[str, CandidateCalculator] = {
    "academic_bab": academic_bab,
    "academic_corr_rewire": academic_corr_rewire,
    "academic_high52w": academic_high52w,
    "academic_illiq": academic_illiq,
    "academic_retskew": academic_retskew,
    "academic_strev": academic_strev,
    "qlib_kmid2": qlib_kmid2,
    "qlib_rsv20": qlib_rsv20,
    "vibe_inverse_volume_growth": vibe_inverse_volume_growth,
    "vibe_long_term_reversal": vibe_long_term_reversal,
}
