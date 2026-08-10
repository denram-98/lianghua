"""相关结构稳定性候选的精确、PIT 感知滚动实现。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
import pandas as pd
from scipy.linalg.blas import dger

from .context import PIT_MEMBERSHIP_COLUMN


@dataclass
class _RollingCompleteStats:
    cross: np.ndarray
    total: np.ndarray
    total_sq: np.ndarray
    count: np.ndarray

    @classmethod
    def from_window(cls, window: np.ndarray) -> "_RollingCompleteStats":
        observed = np.isfinite(window)
        filled = np.where(observed, window, 0.0)
        return cls(
            cross=np.asfortranarray(filled.T @ filled),
            total=filled.sum(axis=0),
            total_sq=(filled * filled).sum(axis=0),
            count=observed.sum(axis=0).astype(np.int64),
        )

    def slide(self, incoming: np.ndarray, outgoing: np.ndarray) -> None:
        incoming_ok = np.isfinite(incoming)
        outgoing_ok = np.isfinite(outgoing)
        incoming_filled = np.where(incoming_ok, incoming, 0.0)
        outgoing_filled = np.where(outgoing_ok, outgoing, 0.0)
        self.cross = dger(
            1.0,
            incoming_filled,
            incoming_filled,
            a=self.cross,
            overwrite_a=1,
        )
        self.cross = dger(
            -1.0,
            outgoing_filled,
            outgoing_filled,
            a=self.cross,
            overwrite_a=1,
        )
        self.total += incoming_filled - outgoing_filled
        self.total_sq += (
            incoming_filled * incoming_filled
            - outgoing_filled * outgoing_filled
        )
        self.count += incoming_ok.astype(np.int64)
        self.count -= outgoing_ok.astype(np.int64)


def _window_corr(window: np.ndarray, min_obs: int) -> np.ndarray:
    """与固定 Vibe 上游缺失值语义一致的相关矩阵。"""
    observed = np.isfinite(window)
    n_obs = observed.sum(axis=0)
    enough = n_obs >= min_obs
    filled = np.where(observed, window, 0.0)
    mean = filled.sum(axis=0) / np.maximum(n_obs, 1)
    centered = np.where(observed, window - mean, 0.0)
    norm = np.sqrt((centered * centered).sum(axis=0))
    scaled = centered / np.where(norm > 0.0, norm, np.nan)
    corr = scaled.T @ scaled
    corr[~enough, :] = np.nan
    corr[:, ~enough] = np.nan
    return corr


def _complete_corr(
    stats: _RollingCompleteStats,
    window: int,
) -> np.ndarray:
    centered_cross = stats.cross - np.outer(
        stats.total,
        stats.total,
    ) / float(window)
    variance_sum = stats.total_sq - (
        stats.total * stats.total / float(window)
    )
    variance_sum = np.maximum(variance_sum, 0.0)
    norm = np.sqrt(variance_sum)
    corr = centered_cross / np.outer(
        np.where(norm > 0.0, norm, np.nan),
        np.where(norm > 0.0, norm, np.nan),
    )
    return corr


def _positive_int(parameters: Mapping[str, Any], key: str) -> int:
    value = int(parameters[key])
    if value <= 0:
        raise ValueError(f"{key} 必须为正整数")
    return value


def academic_corr_rewire(
    prices: pd.DataFrame,
    parameters: Mapping[str, Any],
) -> pd.DataFrame:
    """按同日 PIT 成员计算负相关重连分数。"""
    event_window = _positive_int(parameters, "event_window")
    calm_window = _positive_int(parameters, "calm_window")
    min_peers = _positive_int(parameters, "min_peers")
    min_coverage = float(parameters["min_coverage"])
    if not 0.0 < min_coverage <= 1.0:
        raise ValueError("min_coverage 必须在 (0, 1] 内")
    required = {"date", "code", "close", PIT_MEMBERSHIP_COLUMN}
    missing = sorted(required - set(prices.columns))
    if missing:
        raise ValueError("corr_rewire 原型缺少输入列: " + ", ".join(missing))
    if not pd.api.types.is_bool_dtype(prices[PIT_MEMBERSHIP_COLUMN]):
        raise ValueError(f"{PIT_MEMBERSHIP_COLUMN} 必须是布尔列")

    keys = prices[["date", "code"]].copy()
    keys["date"] = pd.to_datetime(keys["date"], errors="raise").dt.normalize()
    keys["code"] = keys["code"].astype(str)
    if keys.duplicated(["date", "code"]).any():
        raise ValueError("corr_rewire 原型输入存在重复 date+code")
    work = prices.copy()
    work["date"] = keys["date"]
    work["code"] = keys["code"]
    close = work.pivot(index="date", columns="code", values="close").sort_index()
    member = (
        work.pivot(
            index="date",
            columns="code",
            values=PIT_MEMBERSHIP_COLUMN,
        )
        .reindex(index=close.index, columns=close.columns)
        .fillna(False)
        .astype(bool)
    )
    returns = close.pct_change(fill_method=None).to_numpy(dtype=float)
    member_values = member.to_numpy(dtype=bool)
    n_dates, n_codes = returns.shape
    scores = np.full((n_dates, n_codes), np.nan, dtype=float)
    warmup = calm_window + event_window
    min_event = int(np.ceil(min_coverage * event_window))
    min_calm = int(np.ceil(min_coverage * calm_window))

    active: np.ndarray | None = None
    event_stats: _RollingCompleteStats | None = None
    calm_stats: _RollingCompleteStats | None = None
    diagonal_cache: dict[int, np.ndarray] = {}
    for index in range(warmup - 1, n_dates):
        current = np.flatnonzero(member_values[index])
        if len(current) <= min_peers:
            active = None
            event_stats = None
            calm_stats = None
            continue
        changed = active is None or not np.array_equal(active, current)
        event_slice = slice(index - event_window + 1, index + 1)
        calm_slice = slice(
            index - warmup + 1,
            index - event_window + 1,
        )
        if changed:
            active = current
            event_stats = _RollingCompleteStats.from_window(
                returns[event_slice, :][:, active]
            )
            calm_stats = _RollingCompleteStats.from_window(
                returns[calm_slice, :][:, active]
            )
        else:
            assert event_stats is not None and calm_stats is not None
            event_stats.slide(
                returns[index, active],
                returns[index - event_window, active],
            )
            calm_stats.slide(
                returns[index - event_window, active],
                returns[index - warmup, active],
            )

        assert event_stats is not None and calm_stats is not None
        if (
            np.all(event_stats.count == event_window)
            and np.all(calm_stats.count == calm_window)
        ):
            event_corr = _complete_corr(event_stats, event_window)
            calm_corr = _complete_corr(calm_stats, calm_window)
        else:
            event_corr = _window_corr(
                returns[event_slice, :][:, active],
                min_event,
            )
            calm_corr = _window_corr(
                returns[calm_slice, :][:, active],
                min_calm,
            )

        delta = np.abs(event_corr - calm_corr)
        diagonal = diagonal_cache.setdefault(
            len(active),
            np.arange(len(active)),
        )
        delta[diagonal, diagonal] = np.nan
        finite = np.isfinite(delta)
        peer_count = finite.sum(axis=1)
        row_mean = np.where(finite, delta, 0.0).sum(axis=1)
        row_mean = row_mean / np.where(
            peer_count >= min_peers,
            peer_count,
            np.nan,
        )
        raw = -row_mean
        valid_raw = np.isfinite(raw)
        if valid_raw.sum() < 2:
            continue
        raw_mean = raw[valid_raw].mean()
        raw_std = raw[valid_raw].std(ddof=1)
        if raw_std > 0.0:
            scores[index, active] = (raw - raw_mean) / raw_std

    wide = pd.DataFrame(scores, index=close.index, columns=close.columns)
    long = (
        wide.rename_axis(index="date", columns="code")
        .stack(future_stack=True)
        .rename("value")
        .reset_index()
    )
    result = keys.merge(long, on=["date", "code"], how="left", validate="one_to_one")
    return result.sort_values(["date", "code"]).reset_index(drop=True)


__all__ = ["academic_corr_rewire"]
