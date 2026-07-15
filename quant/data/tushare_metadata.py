"""Tushare Pro 日频元数据：历史 ST、停复牌、复权因子、行业。"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from .codes import normalize_stock_code, to_tushare_code
from .fetchers.tushare_source import resolve_tushare_token

logger = logging.getLogger(__name__)


@dataclass
class TushareMetadataClient:
    """封装 Tushare 元数据接口（带简单限速）。"""

    token: Optional[str] = None
    rate_limit_per_minute: int = 80
    _api: object = field(default=None, init=False, repr=False)
    _call_count: int = field(default=0, init=False, repr=False)
    _minute_start: float = field(default=0.0, init=False, repr=False)

    def __post_init__(self) -> None:
        tok = resolve_tushare_token(self.token)
        self.token = tok
        if not tok:
            return
        try:
            import tushare as ts

            ts.set_token(tok)
            self._api = ts.pro_api()
        except Exception as e:
            logger.warning("Tushare 元数据客户端初始化失败: %s", e)
            self._api = None

    @property
    def available(self) -> bool:
        return self._api is not None

    def _throttle(self) -> None:
        now = time.time()
        if self._minute_start <= 0 or now - self._minute_start >= 60:
            self._minute_start = now
            self._call_count = 0
        if self._call_count >= self.rate_limit_per_minute:
            wait = max(0.0, 60 - (now - self._minute_start)) + 1.0
            logger.warning("Tushare 元数据触达速率上限，等待 %.1fs", wait)
            time.sleep(wait)
            self._minute_start = time.time()
            self._call_count = 0
        self._call_count += 1

    def _call(self, method: str, **kwargs) -> pd.DataFrame:
        if self._api is None:
            return pd.DataFrame()
        self._throttle()
        fn = getattr(self._api, method, None)
        if fn is None:
            logger.warning("Tushare 无接口 %s", method)
            return pd.DataFrame()
        df = fn(**{k: v for k, v in kwargs.items() if v is not None and v != ""})
        return df if df is not None else pd.DataFrame()

    def industry_map(self, codes: list[str]) -> dict[str, str]:
        out = {normalize_stock_code(c): "UNKNOWN" for c in codes}
        if not self.available:
            return out
        try:
            basic = self._call(
                "stock_basic",
                exchange="",
                list_status="L",
                fields="ts_code,symbol,industry",
            )
            for _, row in basic.iterrows():
                sym = row.get("symbol")
                if sym is None and "ts_code" in row:
                    sym = str(row["ts_code"]).split(".")[0]
                c = normalize_stock_code(str(sym))
                if c in out and pd.notna(row.get("industry")):
                    ind = str(row["industry"]).strip()
                    if ind:
                        out[c] = ind
        except Exception as e:
            logger.warning("Tushare stock_basic 失败: %s", e)
        return out

    def fetch_st_periods(
        self,
        codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """返回列: code, entry_date, exit_date（exit 为空表示仍在 ST）。"""
        if not self.available:
            return pd.DataFrame(columns=["code", "entry_date", "exit_date"])
        code_set = {normalize_stock_code(c) for c in codes}
        start_s = pd.Timestamp(start).strftime("%Y%m%d")
        end_s = pd.Timestamp(end).strftime("%Y%m%d")
        frames: list[pd.DataFrame] = []
        try:
            raw = self._call("stock_st", start_date=start_s, end_date=end_s)
            if not raw.empty:
                frames.append(self._normalize_st_periods(raw, code_set))
        except Exception as e:
            logger.warning("Tushare stock_st 批量查询失败: %s", e)

        if frames:
            got = set(pd.concat(frames, ignore_index=True)["code"].unique())
            missing = code_set - got
        else:
            missing = code_set

        for code in sorted(missing):
            try:
                raw = self._call(
                    "stock_st",
                    ts_code=to_tushare_code(code),
                    start_date=start_s,
                    end_date=end_s,
                )
                part = self._normalize_st_periods(raw, {code})
                if not part.empty:
                    frames.append(part)
            except Exception:
                continue

        if not frames:
            return pd.DataFrame(columns=["code", "entry_date", "exit_date"])
        out = pd.concat(frames, ignore_index=True).drop_duplicates()
        return out

    @staticmethod
    def _normalize_st_periods(raw: pd.DataFrame, code_set: set[str]) -> pd.DataFrame:
        if raw.empty:
            return pd.DataFrame(columns=["code", "entry_date", "exit_date"])
        df = raw.copy()
        if "ts_code" in df.columns:
            df["code"] = df["ts_code"].map(
                lambda x: normalize_stock_code(str(x).split(".")[0])
            )
        entry_col = "entry_date" if "entry_date" in df.columns else None
        exit_col = "exit_date" if "exit_date" in df.columns else None
        if entry_col is None:
            return pd.DataFrame(columns=["code", "entry_date", "exit_date"])
        df["entry_date"] = pd.to_datetime(df[entry_col], errors="coerce")
        df["exit_date"] = (
            pd.to_datetime(df[exit_col], errors="coerce") if exit_col else pd.NaT
        )
        df = df[df["code"].isin(code_set)]
        return df[["code", "entry_date", "exit_date"]].dropna(subset=["entry_date"])

    def fetch_suspend_events(
        self,
        codes: list[str],
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """返回列: date, code（停牌日）。"""
        if not self.available:
            return pd.DataFrame(columns=["date", "code"])
        code_set = {normalize_stock_code(c) for c in codes}
        ts_codes = {to_tushare_code(c): c for c in code_set}
        start_s = pd.Timestamp(start).strftime("%Y%m%d")
        end_s = pd.Timestamp(end).strftime("%Y%m%d")
        try:
            raw = self._call(
                "suspend_d",
                start_date=start_s,
                end_date=end_s,
                suspend_type="S",
            )
        except Exception as e:
            logger.warning("Tushare suspend_d 失败: %s", e)
            return pd.DataFrame(columns=["date", "code"])
        if raw.empty:
            return pd.DataFrame(columns=["date", "code"])
        df = raw.copy()
        date_col = "trade_date" if "trade_date" in df.columns else "suspend_date"
        df["date"] = pd.to_datetime(df[date_col], errors="coerce")
        df["code"] = df["ts_code"].map(
            lambda x: ts_codes.get(str(x), normalize_stock_code(str(x).split(".")[0]))
        )
        df = df[df["code"].isin(code_set)]
        return df[["date", "code"]].drop_duplicates()

    def fetch_adj_factor_series(
        self,
        code: str,
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """返回列: date, adj_factor（未复权 daily 接口）。"""
        if not self.available:
            return pd.DataFrame(columns=["date", "adj_factor"])
        start_s = pd.Timestamp(start).strftime("%Y%m%d")
        end_s = pd.Timestamp(end).strftime("%Y%m%d")
        try:
            raw = self._call(
                "daily",
                ts_code=to_tushare_code(code),
                start_date=start_s,
                end_date=end_s,
                fields="ts_code,trade_date,adj_factor",
            )
        except Exception as e:
            logger.warning("[%s] Tushare adj_factor 失败: %s", code, e)
            return pd.DataFrame(columns=["date", "adj_factor"])
        if raw.empty or "adj_factor" not in raw.columns:
            return pd.DataFrame(columns=["date", "adj_factor"])
        out = pd.DataFrame(
            {
                "date": pd.to_datetime(raw["trade_date"], errors="coerce"),
                "adj_factor": pd.to_numeric(raw["adj_factor"], errors="coerce"),
            }
        )
        return out.dropna(subset=["date"])


def apply_st_periods(df: pd.DataFrame, periods: pd.DataFrame) -> pd.DataFrame:
    """按 stock_st 区间标记逐日 is_st。"""
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["is_st"] = False
    if periods.empty:
        return out
    for code, grp in periods.groupby("code"):
        mask_code = out["code"] == code
        if not mask_code.any():
            continue
        dates = out.loc[mask_code, "date"]
        st_flag = pd.Series(False, index=dates.index)
        for _, row in grp.iterrows():
            entry = pd.Timestamp(row["entry_date"])
            exit_raw = row.get("exit_date")
            exit_ts = (
                pd.Timestamp(exit_raw)
                if pd.notna(exit_raw)
                else pd.Timestamp("2099-12-31")
            )
            st_flag |= (dates >= entry) & (dates <= exit_ts)
        out.loc[mask_code, "is_st"] = st_flag.values
    return out


def apply_suspend_events(df: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    if events.empty:
        return out
    ev = events.copy()
    ev["date"] = pd.to_datetime(ev["date"])
    keys = ev.drop_duplicates(["date", "code"]).assign(_ts_suspend=True)
    merged = out.merge(
        keys[["date", "code", "_ts_suspend"]],
        on=["date", "code"],
        how="left",
    )
    from .metadata import infer_suspended_rows

    base = infer_suspended_rows(merged)
    merged["is_suspended"] = base | merged["_ts_suspend"].fillna(False).astype(bool)
    merged = merged.drop(columns=["_ts_suspend"])
    return merged


def merge_adj_factor(df: pd.DataFrame, adj: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    if adj.empty:
        out["adj_factor"] = out.get("adj_factor", 1.0)
        return out.fillna({"adj_factor": 1.0})
    adj = adj.copy()
    adj["date"] = pd.to_datetime(adj["date"])
    merged = out.merge(adj, on="date", how="left", suffixes=("", "_ts"))
    col = "adj_factor_ts" if "adj_factor_ts" in merged.columns else "adj_factor"
    if "adj_factor" in merged.columns and "adj_factor_ts" in merged.columns:
        merged["adj_factor"] = merged["adj_factor_ts"].combine_first(merged["adj_factor"])
        merged = merged.drop(columns=["adj_factor_ts"])
    elif col in merged.columns:
        merged["adj_factor"] = merged[col]
    merged["adj_factor"] = merged["adj_factor"].fillna(1.0)
    return merged


def needs_tushare_daily_enrich(df: pd.DataFrame) -> bool:
    """是否需要 Tushare 日频字段（复权因子全为 1 或元数据占位）。"""
    if df.empty:
        return False
    adj = df["adj_factor"].fillna(1.0) if "adj_factor" in df.columns else pd.Series([1.0])
    adj_flat = bool((adj == 1.0).all())
    unknown = (df["industry"].fillna("UNKNOWN") == "UNKNOWN").mean() if "industry" in df.columns else 1.0
    return adj_flat or unknown >= 0.9


def enrich_prices_with_tushare(
    df: pd.DataFrame,
    codes: list[str],
    start: str,
    end: str,
    *,
    token: Optional[str] = None,
    use_st_periods: bool = True,
    use_suspend: bool = True,
    use_adj_factor: bool = True,
    akshare_fallback: bool = True,
    max_industry_boards: Optional[int] = None,
) -> pd.DataFrame:
    """用 Tushare 补全行业、历史 ST、停牌日与复权因子；缺口由 AkShare 备用。"""
    from .metadata import enrich_with_akshare_metadata, merge_akshare_metadata_gaps

    client = TushareMetadataClient(token=token)
    if not client.available:
        if akshare_fallback:
            logger.warning("Tushare Token 不可用，改用 AkShare 元数据")
            return enrich_with_akshare_metadata(
                df, codes, max_industry_boards=max_industry_boards
            )
        logger.warning("Tushare Token 不可用，跳过日频元数据 enrichment")
        return df

    norm_codes = sorted({normalize_stock_code(c) for c in codes})
    out = df.copy()
    out["code"] = out["code"].map(lambda c: normalize_stock_code(str(c)))
    out["date"] = pd.to_datetime(out["date"])

    industry_map = client.industry_map(norm_codes)
    out["industry"] = out["code"].map(lambda c: industry_map.get(c, "UNKNOWN"))

    if use_st_periods:
        periods = client.fetch_st_periods(norm_codes, start, end)
        out = apply_st_periods(out, periods)
        hit_pct = float(100.0 * out["is_st"].mean()) if len(out) else 0.0
        logger.info(
            "Tushare 历史 ST: %d 段区间, 命中行 %.2f%%",
            len(periods),
            hit_pct,
        )
    else:
        out["is_st"] = out.get("is_st", False)

    if use_suspend:
        sus = client.fetch_suspend_events(norm_codes, start, end)
        out = apply_suspend_events(out, sus)
        logger.info("Tushare 停牌日: %d 条", len(sus))

    if use_adj_factor:
        adj_frames: list[pd.DataFrame] = []
        for code in norm_codes:
            sub = out[out["code"] == code]
            if sub.empty:
                continue
            s = sub["date"].min().strftime("%Y-%m-%d")
            e = sub["date"].max().strftime("%Y-%m-%d")
            adj = client.fetch_adj_factor_series(code, s, e)
            if not adj.empty:
                adj["code"] = code
                adj_frames.append(adj)
        if adj_frames:
            all_adj = pd.concat(adj_frames, ignore_index=True)
            pieces = []
            for code, grp in out.groupby("code"):
                adj_c = all_adj[all_adj["code"] == code][["date", "adj_factor"]]
                pieces.append(merge_adj_factor(grp, adj_c))
            out = pd.concat(pieces, ignore_index=True)
            logger.info(
                "Tushare adj_factor: 非 1 占比 %.1f%%",
                100.0 * (out["adj_factor"].fillna(1.0) != 1.0).mean(),
            )
        else:
            out["adj_factor"] = out.get("adj_factor", 1.0)
    else:
        out["adj_factor"] = out.get("adj_factor", 1.0)

    from .metadata import infer_suspended_rows

    if not use_suspend:
        out["is_suspended"] = infer_suspended_rows(out)

    if akshare_fallback:
        unknown_ratio = (out["industry"].fillna("UNKNOWN") == "UNKNOWN").mean()
        if unknown_ratio > 0.05 or (use_st_periods and not bool(out["is_st"].any())):
            logger.info("Tushare 元数据有缺口，AkShare 备用补全")
            out = merge_akshare_metadata_gaps(
                out, norm_codes, max_industry_boards=max_industry_boards
            )
    return out
