"""严格 Alpha Bench：固定 OOS、随机对照、Walk-Forward 与因子准入。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from quant.backtest.walkforward import make_splits


ALPHA_BENCH_SCHEMA_VERSION = 1
ALPHA_STATES = ("admitted", "rejected", "insufficient_data", "invalid")


class AlphaBenchAdmissionError(RuntimeError):
    """一个或多个正式因子未通过准入。"""


@dataclass(frozen=True)
class AlphaBenchPolicy:
    """正式因子准入契约。"""

    fixed_oos_start: str
    fixed_oos_end: str
    forward_days: int = 5
    train_years: int = 2
    test_months: int = 6
    step_months: int = 6
    random_trials: int = 499
    min_cross_section: int = 20
    min_oos_days: int = 252
    min_signal_label_ratio: float = 0.90
    min_oos_ic_mean: float = 0.01
    min_oos_ic_ir: float = 0.20
    max_random_p_value: float = 0.05
    min_walk_forward_folds: int = 3
    min_positive_fold_ratio: float = 0.60
    min_median_fold_ic: float = 0.0

    def __post_init__(self) -> None:
        if not str(self.fixed_oos_start).strip() or not str(
            self.fixed_oos_end
        ).strip():
            raise ValueError("fixed_oos_start/fixed_oos_end 必须显式配置")
        start = pd.Timestamp(self.fixed_oos_start).normalize()
        end = pd.Timestamp(self.fixed_oos_end).normalize()
        if end < start:
            raise ValueError("fixed_oos_end 不能早于 fixed_oos_start")
        object.__setattr__(self, "fixed_oos_start", start.strftime("%Y-%m-%d"))
        object.__setattr__(self, "fixed_oos_end", end.strftime("%Y-%m-%d"))
        for name in (
            "forward_days",
            "train_years",
            "test_months",
            "step_months",
            "random_trials",
            "min_cross_section",
            "min_oos_days",
            "min_walk_forward_folds",
        ):
            if int(getattr(self, name)) <= 0:
                raise ValueError(f"{name} 必须为正整数")
        if self.min_cross_section < 3:
            raise ValueError("min_cross_section 至少为 3")
        if self.random_trials < 19:
            raise ValueError("random_trials 至少为 19")
        if self.step_months < self.test_months:
            raise ValueError(
                "step_months 必须不小于 test_months，禁止重叠测试窗口"
            )
        for name in (
            "min_signal_label_ratio",
            "max_random_p_value",
            "min_positive_fold_ratio",
        ):
            value = float(getattr(self, name))
            if not 0 <= value <= 1:
                raise ValueError(f"{name} 必须在 [0, 1] 内")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AlphaBenchResult:
    """Alpha Bench 的机器可读结果和准入门禁。"""

    summary: pd.DataFrame
    folds: pd.DataFrame
    random_controls: pd.DataFrame
    policy: AlphaBenchPolicy
    random_seed: int
    validity_issues: tuple[str, ...] = ()

    @property
    def all_admitted(self) -> bool:
        return bool(
            len(self.summary) and self.summary["state"].eq("admitted").all()
        )

    def require_admission(self) -> None:
        failed = self.summary.loc[
            ~self.summary["state"].eq("admitted"), "factor"
        ].astype(str)
        if len(failed):
            raise AlphaBenchAdmissionError(
                "Alpha Bench 未准入因子: " + ", ".join(failed)
            )

    def write(self, output_dir: str | Path) -> list[Path]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        paths = [
            target / "alpha_bench_summary.csv",
            target / "alpha_bench_folds.csv",
            target / "alpha_bench_random_controls.csv",
            target / "alpha_bench_report.json",
        ]
        _atomic_write_csv(paths[0], self.summary)
        _atomic_write_csv(paths[1], self.folds)
        _atomic_write_csv(paths[2], self.random_controls)
        _atomic_write_json(
            paths[3],
            {
                "schema_version": ALPHA_BENCH_SCHEMA_VERSION,
                "all_admitted": self.all_admitted,
                "random_seed": self.random_seed,
                "validity_issues": list(self.validity_issues),
                "policy": self.policy.to_dict(),
                "summary": _records(self.summary),
                "folds": _records(self.folds),
            },
        )
        return paths


def _atomic_write_csv(path: Path, frame: pd.DataFrame) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    os.close(fd)
    temp = Path(raw)
    try:
        frame.to_csv(temp, index=False)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _json_default(value: Any) -> Any:
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"无法序列化 {type(value).__name__}")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    fd, raw = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                payload,
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
                default=_json_default,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    clean = frame.astype(object).where(pd.notna(frame), None)
    return clean.to_dict(orient="records")


def _normalise_inputs(
    signals: pd.DataFrame,
    forward_returns: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    missing_signals = sorted({"date", "code"} - set(signals.columns))
    missing_forward = sorted(
        {"date", "code", "forward_return"} - set(forward_returns.columns)
    )
    if missing_signals:
        raise ValueError(
            f"Alpha Bench signals 缺少列: {', '.join(missing_signals)}"
        )
    if missing_forward:
        raise ValueError(
            f"Alpha Bench forward_returns 缺少列: "
            f"{', '.join(missing_forward)}"
        )
    left = signals.copy()
    right = forward_returns.copy()
    for frame in (left, right):
        frame["date"] = pd.to_datetime(
            frame["date"], errors="raise"
        ).dt.normalize()
        frame["code"] = frame["code"].astype(str)
    for label, frame in (("signals", left), ("forward_returns", right)):
        duplicated = frame.duplicated(["date", "code"], keep=False)
        if duplicated.any():
            raise ValueError(
                f"Alpha Bench {label} 存在重复 date+code: "
                f"{int(duplicated.sum())} 行"
            )
    right["forward_return"] = pd.to_numeric(
        right["forward_return"], errors="coerce"
    )
    return left, right


def _rank_groups(
    merged: pd.DataFrame,
    factor: str,
    *,
    min_cross_section: int,
) -> list[tuple[pd.Timestamp, np.ndarray, np.ndarray, float]]:
    groups: list[tuple[pd.Timestamp, np.ndarray, np.ndarray, float]] = []
    for date, cross_section in merged.groupby("date", sort=True):
        valid = cross_section[[factor, "forward_return"]].dropna()
        if len(valid) < min_cross_section:
            continue
        x = valid[factor].rank(method="average").to_numpy(
            dtype=float, copy=True
        )
        y = valid["forward_return"].rank(method="average").to_numpy(
            dtype=float, copy=True
        )
        x -= x.mean()
        y -= y.mean()
        x_norm = np.linalg.norm(x)
        y_norm = np.linalg.norm(y)
        if x_norm <= 1e-12 or y_norm <= 1e-12:
            continue
        x /= x_norm
        y /= y_norm
        groups.append((pd.Timestamp(date), x, y, float(np.dot(x, y))))
    return groups


def _purge_tail(
    groups: list[tuple[pd.Timestamp, np.ndarray, np.ndarray, float]],
    forward_days: int,
) -> list[tuple[pd.Timestamp, np.ndarray, np.ndarray, float]]:
    return groups[:-forward_days] if len(groups) > forward_days else []


def _ic_stats(values: Iterable[float]) -> tuple[int, float, float, float]:
    series = pd.Series(list(values), dtype=float).dropna()
    if series.empty:
        return 0, float("nan"), float("nan"), float("nan")
    mean = float(series.mean())
    std = float(series.std())
    if pd.isna(std):
        ic_ir = float("nan")
    elif std <= 1e-12:
        ic_ir = 999.0 if mean > 0 else -999.0 if mean < 0 else 0.0
    else:
        ic_ir = mean / std
    return int(len(series)), mean, std, float(ic_ir)


def _factor_seed(random_seed: int, factor: str) -> int:
    digest = hashlib.sha256(factor.encode("utf-8")).digest()
    return (int(random_seed) + int.from_bytes(digest[:4], "little")) % (2**32)


def _random_control(
    groups: list[tuple[pd.Timestamp, np.ndarray, np.ndarray, float]],
    *,
    factor: str,
    trials: int,
    random_seed: int,
) -> tuple[pd.DataFrame, float]:
    if not groups:
        return pd.DataFrame(columns=["factor", "trial", "ic_mean"]), float("nan")
    rng = np.random.default_rng(_factor_seed(random_seed, factor))
    observed = float(np.mean([group[3] for group in groups]))
    random_sums = np.zeros(trials, dtype=float)
    for _, x, y, _ in groups:
        permutation_order = np.argsort(
            rng.random((trials, len(x))), axis=1
        )
        random_sums += x[permutation_order] @ y
    random_means = random_sums / len(groups)
    p_value = (1 + int(np.count_nonzero(random_means >= observed))) / (
        trials + 1
    )
    return (
        pd.DataFrame(
            {
                "factor": factor,
                "trial": range(1, trials + 1),
                "ic_mean": random_means,
            }
        ),
        float(p_value),
    )


def _empty_summary(
    factor: str,
    policy: AlphaBenchPolicy,
    reason: str,
) -> dict[str, Any]:
    return {
        "factor": factor,
        "state": "insufficient_data",
        "admitted": False,
        "oos_start": policy.fixed_oos_start,
        "oos_end": policy.fixed_oos_end,
        "oos_days": 0,
        "signal_label_coverage": 0.0,
        "oos_ic_mean": np.nan,
        "oos_ic_std": np.nan,
        "oos_ic_ir": np.nan,
        "random_p_value_raw": np.nan,
        "random_p_value_adjusted": np.nan,
        "walk_forward_folds": 0,
        "positive_fold_ratio": np.nan,
        "median_fold_ic": np.nan,
        "gates_failed": reason,
    }


def run_alpha_bench(
    signals: pd.DataFrame,
    forward_returns: pd.DataFrame,
    *,
    factor_columns: Iterable[str],
    policy: AlphaBenchPolicy,
    random_seed: int,
    validity_issues: Iterable[str] = (),
) -> AlphaBenchResult:
    """一次调用完成所有正式因子的严格准入评测。"""
    left, right = _normalise_inputs(signals, forward_returns)
    factors = list(dict.fromkeys(str(name) for name in factor_columns if str(name)))
    issues = tuple(
        dict.fromkeys(str(issue) for issue in validity_issues if str(issue))
    )
    if not factors:
        raise ValueError("Alpha Bench factor_columns 不能为空")
    hypothesis_count = max(
        1, sum(factor in left.columns for factor in factors)
    )
    summary_rows: list[dict[str, Any]] = []
    fold_rows: list[dict[str, Any]] = []
    random_frames: list[pd.DataFrame] = []
    oos_start = pd.Timestamp(policy.fixed_oos_start)
    oos_end = pd.Timestamp(policy.fixed_oos_end)

    for factor in factors:
        if factor not in left.columns:
            summary_rows.append(
                _empty_summary(factor, policy, "missing_factor_column")
            )
            continue
        factor_frame = left[["date", "code", factor]].copy()
        factor_frame[factor] = pd.to_numeric(
            factor_frame[factor], errors="coerce"
        )
        merged = factor_frame.merge(
            right,
            on=["date", "code"],
            how="right",
            validate="one_to_one",
        )
        oos_dates = sorted(
            pd.DatetimeIndex(
                right.loc[
                    right["date"].between(oos_start, oos_end), "date"
                ].unique()
            )
        )
        eligible_dates = oos_dates[:-policy.forward_days]
        eligible_oos = merged[merged["date"].isin(eligible_dates)]
        complete_pairs = eligible_oos[[factor, "forward_return"]].notna().all(
            axis=1
        )
        signal_label_coverage = (
            float(complete_pairs.mean()) if len(eligible_oos) else 0.0
        )
        groups = _rank_groups(
            merged,
            factor,
            min_cross_section=policy.min_cross_section,
        )
        oos_groups = _purge_tail(
            [group for group in groups if oos_start <= group[0] <= oos_end],
            policy.forward_days,
        )
        oos_days, oos_mean, oos_std, oos_ir = _ic_stats(
            group[3] for group in oos_groups
        )
        random_frame, raw_p = _random_control(
            oos_groups,
            factor=factor,
            trials=policy.random_trials,
            random_seed=random_seed,
        )
        random_frames.append(random_frame)
        adjusted_p = (
            min(1.0, raw_p * hypothesis_count)
            if pd.notna(raw_p)
            else float("nan")
        )
        development_dates = [group[0] for group in groups if group[0] < oos_start]
        splits = make_splits(
            development_dates,
            train_years=policy.train_years,
            test_months=policy.test_months,
            step_months=policy.step_months,
        )
        factor_folds: list[dict[str, Any]] = []
        for index, split in enumerate(splits, 1):
            test_groups = _purge_tail(
                [
                    group
                    for group in groups
                    if split.test_start <= group[0] <= split.test_end
                    and group[0] < oos_start
                ],
                policy.forward_days,
            )
            n_days, fold_mean, fold_std, fold_ir = _ic_stats(
                group[3] for group in test_groups
            )
            if not n_days:
                continue
            row = {
                "factor": factor,
                "fold": index,
                "train_start": split.train_start.strftime("%Y-%m-%d"),
                "train_end": split.train_end.strftime("%Y-%m-%d"),
                "test_start": split.test_start.strftime("%Y-%m-%d"),
                "test_end": split.test_end.strftime("%Y-%m-%d"),
                "n_days": n_days,
                "ic_mean": fold_mean,
                "ic_std": fold_std,
                "ic_ir": fold_ir,
                "positive": bool(fold_mean > 0),
            }
            factor_folds.append(row)
            fold_rows.append(row)
        fold_means = [float(row["ic_mean"]) for row in factor_folds]
        positive_ratio = (
            float(np.mean(np.array(fold_means) > 0))
            if fold_means
            else float("nan")
        )
        median_fold = (
            float(np.median(fold_means)) if fold_means else float("nan")
        )
        insufficient: list[str] = []
        if signal_label_coverage < policy.min_signal_label_ratio:
            insufficient.append("min_signal_label_ratio")
        if oos_days < policy.min_oos_days:
            insufficient.append("min_oos_days")
        if len(factor_folds) < policy.min_walk_forward_folds:
            insufficient.append("min_walk_forward_folds")
        failures: list[str] = []
        if pd.isna(oos_mean) or oos_mean < policy.min_oos_ic_mean:
            failures.append("min_oos_ic_mean")
        if pd.isna(oos_ir) or oos_ir < policy.min_oos_ic_ir:
            failures.append("min_oos_ic_ir")
        if pd.isna(adjusted_p) or adjusted_p > policy.max_random_p_value:
            failures.append("max_random_p_value")
        if pd.isna(positive_ratio) or positive_ratio < policy.min_positive_fold_ratio:
            failures.append("min_positive_fold_ratio")
        if pd.isna(median_fold) or median_fold < policy.min_median_fold_ic:
            failures.append("min_median_fold_ic")
        state = (
            "insufficient_data"
            if insufficient
            else "rejected"
            if failures
            else "admitted"
        )
        summary_rows.append(
            {
                "factor": factor,
                "state": state,
                "admitted": state == "admitted",
                "oos_start": policy.fixed_oos_start,
                "oos_end": policy.fixed_oos_end,
                "oos_days": oos_days,
                "oos_ic_mean": oos_mean,
                "signal_label_coverage": signal_label_coverage,
                "oos_ic_std": oos_std,
                "oos_ic_ir": oos_ir,
                "random_p_value_raw": raw_p,
                "random_p_value_adjusted": adjusted_p,
                "walk_forward_folds": len(factor_folds),
                "positive_fold_ratio": positive_ratio,
                "median_fold_ic": median_fold,
                "gates_failed": ";".join(insufficient + failures),
            }
        )

    summary = pd.DataFrame(summary_rows)
    folds = pd.DataFrame(
        fold_rows,
        columns=[
            "factor",
            "fold",
            "train_start",
            "train_end",
            "test_start",
            "test_end",
            "n_days",
            "ic_mean",
            "ic_std",
            "ic_ir",
            "positive",
        ],
    )
    random_controls = (
        pd.concat(random_frames, ignore_index=True)
        if random_frames
        else pd.DataFrame(columns=["factor", "trial", "ic_mean"])
    )
    if issues:
        integrity_failure = "integrity:" + ";integrity:".join(issues)
        summary["state"] = "invalid"
        summary["admitted"] = False
        summary["gates_failed"] = summary["gates_failed"].map(
            lambda value: ";".join(
                part for part in (str(value), integrity_failure) if part
            )
        )
    return AlphaBenchResult(
        summary=summary,
        folds=folds,
        random_controls=random_controls,
        policy=policy,
        random_seed=int(random_seed),
        validity_issues=issues,
    )
