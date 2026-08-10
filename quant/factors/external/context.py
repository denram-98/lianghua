"""外部候选因子的显式 PIT 计算上下文。"""
from __future__ import annotations

import hashlib
import json
from typing import Any

import pandas as pd

from quant.data.codes import normalize_stock_code

PIT_MEMBERSHIP_COLUMN = "candidate_pit_member"


def _sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def attach_pit_membership_context(
    prices: pd.DataFrame,
    membership: pd.DataFrame,
    *,
    strict: bool = True,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """给完整历史行情加同日 PIT 成员标记，不过滤调入前价格历史。"""
    required = {"date", "code"}
    missing_prices = sorted(required - set(prices.columns))
    missing_membership = sorted(required - set(membership.columns))
    if missing_prices:
        raise ValueError(
            "prices 缺少 PIT 上下文合并列: " + ", ".join(missing_prices)
        )
    if missing_membership:
        raise ValueError(
            "membership 缺少 PIT 上下文合并列: "
            + ", ".join(missing_membership)
        )
    if PIT_MEMBERSHIP_COLUMN in prices.columns:
        raise ValueError(f"prices 已包含保留列 {PIT_MEMBERSHIP_COLUMN}")
    if prices.empty or membership.empty:
        raise ValueError("PIT 上下文的 prices/membership 不能为空")

    left = prices.copy()
    left["date"] = pd.to_datetime(left["date"], errors="raise").dt.normalize()
    left["code"] = left["code"].astype(str).map(normalize_stock_code)
    if left.duplicated(["date", "code"]).any():
        raise ValueError("prices 在 PIT 上下文合并前存在重复 date+code")

    panel = membership[["date", "code"]].copy()
    panel["date"] = pd.to_datetime(
        panel["date"], errors="raise"
    ).dt.normalize()
    panel["code"] = panel["code"].astype(str).map(normalize_stock_code)
    if panel.duplicated(["date", "code"]).any():
        raise ValueError("membership 在 PIT 上下文合并前存在重复 date+code")
    panel = panel.sort_values(["date", "code"]).reset_index(drop=True)

    price_dates = pd.DatetimeIndex(left["date"].unique()).sort_values()
    membership_dates = pd.DatetimeIndex(panel["date"].unique()).sort_values()
    if strict and not price_dates.equals(membership_dates):
        missing_dates = membership_dates.difference(price_dates)
        extra_dates = price_dates.difference(membership_dates)
        raise ValueError(
            "PIT membership 与行情日期不一致: "
            f"缺行情日期={len(missing_dates)}, 缺成员日期={len(extra_dates)}"
        )

    price_keys = pd.MultiIndex.from_frame(left[["date", "code"]])
    member_keys = pd.MultiIndex.from_frame(panel[["date", "code"]])
    missing_pairs = member_keys.difference(price_keys)
    if strict and len(missing_pairs):
        sample = [
            f"{pd.Timestamp(date).date()}:{code}"
            for date, code in missing_pairs[:10]
        ]
        raise ValueError(
            "PIT membership 存在无行情的成员 date+code: "
            f"{len(missing_pairs)}，样例={sample}"
        )

    marked = panel.assign(**{PIT_MEMBERSHIP_COLUMN: True})
    result = left.merge(
        marked,
        on=["date", "code"],
        how="left",
        validate="one_to_one",
    )
    result[PIT_MEMBERSHIP_COLUMN] = (
        result[PIT_MEMBERSHIP_COLUMN].fillna(False).astype(bool)
    )
    result = result.sort_values(["date", "code"]).reset_index(drop=True)
    report = {
        "schema_version": 1,
        "context_column": PIT_MEMBERSHIP_COLUMN,
        "strict": bool(strict),
        "price_rows": int(len(result)),
        "price_dates": int(result["date"].nunique()),
        "membership_rows": int(len(panel)),
        "membership_dates": int(panel["date"].nunique()),
        "member_ratio": float(result[PIT_MEMBERSHIP_COLUMN].mean()),
        "missing_membership_price_pairs": int(len(missing_pairs)),
        "context_sha256": _sha256(
            [
                [date.strftime("%Y-%m-%d"), code]
                for date, code in panel[["date", "code"]].itertuples(
                    index=False, name=None
                )
            ]
        ),
        "auto_modify_strategy": False,
    }
    return result, report


__all__ = ["PIT_MEMBERSHIP_COLUMN", "attach_pit_membership_context"]
