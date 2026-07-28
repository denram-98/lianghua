"""财务快照的统一接口：多源获取、PIT 对齐、覆盖率门禁与缓存复用。"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

from .codes import normalize_stock_code

logger = logging.getLogger(__name__)

FINANCIAL_COLUMNS = [
    "roe",
    "roa",
    "gross_margin",
    "net_margin",
    "eps",
    "profit_yoy",
    "revenue_yoy",
]

# 当前共享策略实际使用的指标。覆盖率门禁以这些列为准，而不是未参与打分的列。
FINANCIAL_FACTOR_COLUMNS = [
    "roe",
    "net_margin",
    "roa",
    "profit_yoy",
    "revenue_yoy",
]

FINANCIAL_LINEAGE_COLUMNS = [
    "financial_ann_date",
    "financial_end_date",
    "financial_source",
]


class FinancialDataError(RuntimeError):
    """财务数据无法满足共享策略契约。"""


def normalize_financial_panel(df: pd.DataFrame, *, source: str) -> pd.DataFrame:
    """把 Adapter 输出标准化为 [code, ann_date, end_date, metrics...]。

    同一报告期的不同公告/修订版本必须保留；仅删除同一公告版本的重复行。
    """
    if df is None or df.empty:
        return pd.DataFrame(
            columns=["code", "ann_date", "end_date", *FINANCIAL_COLUMNS, "source"]
        )

    out = df.copy()
    required = {"code", "ann_date", "end_date"}
    missing = required - set(out.columns)
    if missing:
        raise FinancialDataError(f"{source} 财务 Adapter 缺少列: {sorted(missing)}")

    out["code"] = out["code"].astype(str).map(normalize_stock_code)
    out["ann_date"] = pd.to_datetime(out["ann_date"], errors="coerce")
    out["end_date"] = pd.to_datetime(out["end_date"], errors="coerce")
    for col in FINANCIAL_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out["source"] = source
    out = out.dropna(subset=["ann_date", "end_date"])
    out = out.sort_values(["code", "ann_date", "end_date"])
    out = out.drop_duplicates(
        subset=["code", "ann_date", "end_date"], keep="last"
    )
    return out[
        ["code", "ann_date", "end_date", *FINANCIAL_COLUMNS, "source"]
    ].reset_index(drop=True)


def align_financials_to_daily(
    prices: pd.DataFrame,
    fin_panel: pd.DataFrame,
    *,
    announcement_lag_days: int = 1,
) -> pd.DataFrame:
    """把财务公告按公告日滞后对齐到日线，只使用当时已披露的版本。"""
    if prices.empty:
        return prices

    out = prices.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["code"] = out["code"].astype(str).map(normalize_stock_code)
    drop_cols = [
        c for c in [*FINANCIAL_COLUMNS, *FINANCIAL_LINEAGE_COLUMNS] if c in out.columns
    ]
    if drop_cols:
        out = out.drop(columns=drop_cols)

    if fin_panel is None or fin_panel.empty:
        for col in FINANCIAL_COLUMNS:
            out[col] = np.nan
        out["financial_ann_date"] = pd.NaT
        out["financial_end_date"] = pd.NaT
        out["financial_source"] = pd.NA
        return out

    fin = fin_panel.copy()
    fin["ann_date"] = pd.to_datetime(fin["ann_date"], errors="coerce")
    fin["end_date"] = pd.to_datetime(fin["end_date"], errors="coerce")
    fin["effective_date"] = fin["ann_date"] + pd.Timedelta(
        days=max(0, int(announcement_lag_days))
    )
    metric_cols = [c for c in FINANCIAL_COLUMNS if c in fin.columns]
    if "source" not in fin.columns:
        fin["source"] = "unknown"

    # 同一天披露多期报告时，最新报告期代表当日收盘后可见的最新快照。
    fin = fin.sort_values(["code", "effective_date", "end_date"])
    fin = fin.drop_duplicates(["code", "effective_date"], keep="last")

    pieces: list[pd.DataFrame] = []
    for code, grp in out.groupby("code", sort=False):
        base = grp.sort_values("date").reset_index(drop=True)
        f = fin[fin["code"] == code].sort_values("effective_date")
        if f.empty:
            for col in FINANCIAL_COLUMNS:
                base[col] = np.nan
            base["financial_ann_date"] = pd.NaT
            base["financial_end_date"] = pd.NaT
            base["financial_source"] = pd.NA
            pieces.append(base)
            continue
        right = f[
            ["effective_date", "ann_date", "end_date", "source", *metric_cols]
        ].rename(
            columns={
                "effective_date": "date",
                "ann_date": "financial_ann_date",
                "end_date": "financial_end_date",
                "source": "financial_source",
            }
        )
        merged = pd.merge_asof(base, right, on="date", direction="backward")
        for col in FINANCIAL_COLUMNS:
            if col not in merged.columns:
                merged[col] = np.nan
        pieces.append(merged)

    return pd.concat(pieces, ignore_index=True).sort_values(["code", "date"])


def carry_forward_financials(prices: pd.DataFrame) -> pd.DataFrame:
    """把每只股票最后一个已披露财务快照延续到新增行情日。"""
    if prices is None or prices.empty:
        return prices
    cols = [
        c for c in [*FINANCIAL_COLUMNS, *FINANCIAL_LINEAGE_COLUMNS] if c in prices.columns
    ]
    if not cols:
        return prices
    out = prices.sort_values(["code", "date"]).copy()
    out[cols] = out.groupby("code", sort=False)[cols].ffill()
    return out.reset_index(drop=True)


def latest_financial_coverage(
    prices: pd.DataFrame,
    *,
    metric_columns: Sequence[str] = FINANCIAL_FACTOR_COLUMNS,
    min_metrics_per_stock: int = 3,
) -> float:
    """最新行情截面中，满足最少指标数的股票占比。"""
    if prices is None or prices.empty or "date" not in prices.columns:
        return 0.0
    if any(c not in prices.columns for c in metric_columns):
        return 0.0
    dates = pd.to_datetime(prices["date"])
    latest = prices.loc[dates == dates.max()]
    if latest.empty:
        return 0.0
    required = max(1, min(int(min_metrics_per_stock), len(metric_columns)))
    return float(latest[list(metric_columns)].notna().sum(axis=1).ge(required).mean())


def needs_financial_enrich(
    prices: pd.DataFrame,
    *,
    min_latest_coverage: float = 0.80,
    min_metrics_per_stock: int = 3,
    require_lineage: bool = True,
) -> bool:
    """缓存是否需要重新抓取财务快照。门禁只看最新截面。"""
    if prices is None or prices.empty:
        return True
    if any(c not in prices.columns for c in FINANCIAL_FACTOR_COLUMNS):
        return True
    if require_lineage and any(c not in prices.columns for c in FINANCIAL_LINEAGE_COLUMNS):
        return True
    coverage = latest_financial_coverage(
        prices, min_metrics_per_stock=min_metrics_per_stock
    )
    return coverage < float(min_latest_coverage)


def validate_financial_coverage(
    prices: pd.DataFrame,
    *,
    min_latest_coverage: float = 0.80,
    min_metrics_per_stock: int = 3,
    require_lineage: bool = True,
) -> list[str]:
    """返回适合盘前门禁展示的财务数据错误。"""
    errors: list[str] = []
    missing = [c for c in FINANCIAL_FACTOR_COLUMNS if c not in prices.columns]
    if missing:
        return [f"财务因子列缺失: {', '.join(missing)}"]
    if require_lineage:
        lineage_missing = [c for c in FINANCIAL_LINEAGE_COLUMNS if c not in prices.columns]
        if lineage_missing:
            errors.append(f"财务 PIT 血缘列缺失: {', '.join(lineage_missing)}")
    coverage = latest_financial_coverage(
        prices, min_metrics_per_stock=min_metrics_per_stock
    )
    if coverage < min_latest_coverage:
        latest = pd.to_datetime(prices["date"]).max().date()
        errors.append(
            f"{latest} 财务因子覆盖率 {coverage:.1%} < {min_latest_coverage:.1%} "
            f"（每只股票至少 {min_metrics_per_stock} 个指标）"
        )
    return errors


def attach_financials_from_cache(
    prices: pd.DataFrame,
    cache_path: str | Path,
    *,
    strict: bool = True,
) -> pd.DataFrame:
    """把统一日线缓存中的 PIT 财务快照附加到另一份日线行情。"""
    path = Path(cache_path)
    if not path.exists():
        if strict:
            raise FinancialDataError(f"共享财务缓存不存在: {path}")
        return prices
    fin = pd.read_parquet(path)
    available = set(fin.columns)
    cols = [
        "date",
        "code",
        *[c for c in [*FINANCIAL_COLUMNS, *FINANCIAL_LINEAGE_COLUMNS] if c in available],
    ]
    fin = fin[cols]
    fin["date"] = pd.to_datetime(fin["date"])
    fin["code"] = fin["code"].astype(str).map(normalize_stock_code)
    fin = fin.drop_duplicates(["date", "code"], keep="last")
    out = prices.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["code"] = out["code"].astype(str).map(normalize_stock_code)
    stale = [c for c in [*FINANCIAL_COLUMNS, *FINANCIAL_LINEAGE_COLUMNS] if c in out.columns]
    if stale:
        out = out.drop(columns=stale)
    return out.merge(fin, on=["date", "code"], how="left", validate="one_to_one")


def save_financial_panel(panel: pd.DataFrame, path: str | Path) -> Path:
    """合并写入不可变 Financial Snapshot panel，保留不同公告/修订版本。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if panel is None or panel.empty:
        raise FinancialDataError("不能保存空 Financial Snapshot panel")
    if "source" in panel.columns:
        incoming = pd.concat(
            [
                normalize_financial_panel(group, source=str(source))
                for source, group in panel.groupby("source", dropna=False)
            ],
            ignore_index=True,
        )
    else:
        incoming = normalize_financial_panel(panel, source="unknown")
    if target.exists():
        existing = pd.read_parquet(target)
        combined = pd.concat([existing, incoming], ignore_index=True)
    else:
        combined = incoming
    combined = combined.sort_values(["code", "ann_date", "end_date", "source"])
    combined = combined.drop_duplicates(
        ["code", "ann_date", "end_date", "source"], keep="last"
    )
    tmp = target.with_suffix(f"{target.suffix}.tmp")
    combined.to_parquet(tmp, index=False)
    tmp.replace(target)
    return target


def attach_financial_panel(
    prices: pd.DataFrame,
    panel_path: str | Path,
    *,
    announcement_lag_days: int = 1,
    strict: bool = True,
) -> pd.DataFrame:
    """从共享 Financial Snapshot panel 对任意日线行情执行 PIT 对齐。"""
    path = Path(panel_path)
    if not path.exists():
        if strict:
            raise FinancialDataError(f"共享 Financial Snapshot 不存在: {path}")
        return prices
    panel = pd.read_parquet(path)
    if panel.empty and strict:
        raise FinancialDataError(f"共享 Financial Snapshot 为空: {path}")
    return align_financials_to_daily(
        prices,
        panel,
        announcement_lag_days=announcement_lag_days,
    )


def financial_manifest_path(cache_path: str | Path) -> Path:
    path = Path(cache_path)
    return path.with_name(f"{path.stem}.financial.json")


def financial_refresh_due(cache_path: str | Path, *, refresh_days: int) -> bool:
    manifest = financial_manifest_path(cache_path)
    if refresh_days <= 0 or not manifest.exists():
        return True
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        checked = pd.Timestamp(payload["checked_at"])
    except (KeyError, ValueError, OSError, json.JSONDecodeError):
        return True
    return pd.Timestamp.now() - checked >= pd.Timedelta(days=refresh_days)


def write_financial_manifest(
    cache_path: str | Path,
    *,
    providers: Iterable[str],
    coverage: float,
) -> None:
    manifest = financial_manifest_path(cache_path)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "providers": list(providers),
        "latest_coverage": float(coverage),
    }
    tmp = manifest.with_suffix(f"{manifest.suffix}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(manifest)


def fetch_financial_panel(
    codes: list[str],
    *,
    start_date: str,
    providers: Sequence[str] = ("tushare", "akshare"),
    token: str | None = None,
) -> pd.DataFrame:
    """按优先级调用财务 Adapter；后续 Adapter 只补前序缺失股票。"""
    wanted = sorted({normalize_stock_code(c) for c in codes})
    remaining = set(wanted)
    frames: list[pd.DataFrame] = []
    for provider in providers:
        if not remaining:
            break
        name = str(provider).strip().lower()
        try:
            if name == "tushare":
                from .tushare_financials import fetch_tushare_financial_panel

                part = fetch_tushare_financial_panel(
                    sorted(remaining), start_date=start_date, token=token
                )
            elif name == "akshare":
                from .akshare_financials import fetch_akshare_financial_panel

                part = fetch_akshare_financial_panel(
                    sorted(remaining), start_date=start_date
                )
            else:
                logger.warning("未知财务数据源，跳过: %s", provider)
                continue
        except Exception as exc:
            logger.warning("财务数据源 %s 失败: %s", name, exc)
            continue
        if part is None or part.empty:
            continue
        normalized = normalize_financial_panel(part, source=name)
        if normalized.empty:
            continue
        frames.append(normalized)
        remaining -= set(normalized["code"].unique())
        logger.info(
            "财务数据源 %s: 覆盖 %d 只，仍缺 %d 只",
            name,
            normalized["code"].nunique(),
            len(remaining),
        )
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def enrich_prices_with_financials(
    prices: pd.DataFrame,
    codes: list[str],
    *,
    start_date: str,
    token: str | None = None,
    announcement_lag_days: int = 1,
    providers: Sequence[str] = ("tushare", "akshare"),
    min_latest_coverage: float = 0.80,
    min_metrics_per_stock: int = 3,
    strict: bool = False,
    panel_cache_path: str | Path | None = None,
) -> pd.DataFrame:
    """多源获取财务快照并 PIT 对齐；失败时保留已有已披露数据。"""
    base = carry_forward_financials(prices)
    panel = fetch_financial_panel(
        codes, start_date=start_date, providers=providers, token=token
    )
    if panel.empty:
        base.attrs["financial_refresh_succeeded"] = False
        if strict:
            raise FinancialDataError("所有财务数据源均未返回有效数据")
        return base
    if panel_cache_path is not None:
        save_financial_panel(panel, panel_cache_path)

    aligned = align_financials_to_daily(
        prices, panel, announcement_lag_days=announcement_lag_days
    )
    # 某个 Adapter 临时缺失时，不回退/擦除缓存中已有的 PIT 值。
    old_cols = [
        c for c in [*FINANCIAL_COLUMNS, *FINANCIAL_LINEAGE_COLUMNS] if c in base.columns
    ]
    if old_cols:
        previous = base[["date", "code", *old_cols]].copy()
        previous = previous.rename(columns={c: f"{c}__old" for c in old_cols})
        aligned = aligned.merge(previous, on=["date", "code"], how="left")
        for col in old_cols:
            aligned[col] = aligned[col].combine_first(aligned.pop(f"{col}__old"))

    coverage = latest_financial_coverage(
        aligned, min_metrics_per_stock=min_metrics_per_stock
    )
    logger.info("最新截面财务覆盖率: %.1f%%", 100.0 * coverage)
    if strict and coverage < min_latest_coverage:
        raise FinancialDataError(
            f"财务覆盖率 {coverage:.1%} < {min_latest_coverage:.1%}"
        )
    aligned.attrs["financial_refresh_succeeded"] = True
    return aligned.sort_values(["code", "date"]).reset_index(drop=True)
