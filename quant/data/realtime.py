"""实时行情聚合层：多源优先级、熔断、补字段、短缓存。"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import time as datetime_time
from typing import Optional, Sequence

import pandas as pd

from .codes import normalize_stock_code
from .fetchers.base import CircuitBreaker
from .proxy_policy import direct_requests_kwargs, domestic_network_session
from .source_policy import DEFAULT_REALTIME_PRIORITY, normalize_realtime_priority

logger = logging.getLogger(__name__)


@dataclass
class RealtimeQuote:
    code: str
    source: str
    name: Optional[str] = None
    price: Optional[float] = None
    change_pct: Optional[float] = None
    change_amount: Optional[float] = None
    open_price: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    pre_close: Optional[float] = None
    volume: Optional[int] = None
    amount: Optional[float] = None
    volume_ratio: Optional[float] = None
    turnover_rate: Optional[float] = None
    pe_ratio: Optional[float] = None
    pb_ratio: Optional[float] = None
    total_mv: Optional[float] = None
    circ_mv: Optional[float] = None
    asof: Optional[pd.Timestamp] = None
    market: Optional[str] = None
    is_suspended: Optional[bool] = None

    def has_basic_data(self) -> bool:
        return self.price is not None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "source": self.source,
            "name": self.name,
            "price": self.price,
            "change_pct": self.change_pct,
            "change_amount": self.change_amount,
            "open_price": self.open_price,
            "high": self.high,
            "low": self.low,
            "pre_close": self.pre_close,
            "volume": self.volume,
            "amount": self.amount,
            "volume_ratio": self.volume_ratio,
            "turnover_rate": self.turnover_rate,
            "pe_ratio": self.pe_ratio,
            "pb_ratio": self.pb_ratio,
            "total_mv": self.total_mv,
            "circ_mv": self.circ_mv,
            "asof": self.asof,
            "market": self.market,
            "is_suspended": self.is_suspended,
        }


@dataclass
class OpenQuote:
    """开盘成交专用报价；未验证的报价绝不携带可成交价格。"""

    code: str
    trade_date: str
    open_price: Optional[float] = None
    status: str = "data_error"
    price_source: Optional[str] = None
    price_asof: Optional[pd.Timestamp] = None
    open_verified: bool = False
    fallback_sources: list[str] = field(default_factory=list)
    is_suspended: bool = False
    message: str = ""


class QuoteSource:
    name: str = "base"

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        raise NotImplementedError


def _safe_float(v) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        f = float(v)
        if pd.isna(f):
            return None
        return f
    except Exception:
        return None


def _safe_int(v) -> Optional[int]:
    try:
        if v is None or v == "":
            return None
        i = int(float(v))
        return i
    except Exception:
        return None


def _market_for_code(code: str) -> str:
    return "SH" if normalize_stock_code(code).startswith(("5", "6", "9")) else "SZ"


def _provider_timestamp(date_value, time_value=None) -> Optional[pd.Timestamp]:
    """只解析供应商明确返回的时间；不能用本机当前时间伪装行情时间。"""
    if date_value is None or str(date_value).strip() in {"", "None", "nan"}:
        return None
    raw = str(date_value).strip()
    if time_value is not None and str(time_value).strip() not in {"", "None", "nan"}:
        raw = f"{raw} {str(time_value).strip()}"
    try:
        return pd.Timestamp(raw)
    except Exception:
        return None


def _safe_suspended(value) -> Optional[bool]:
    if value is None or str(value).strip() in {"", "None", "nan"}:
        return None
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "是", "停牌", "suspended"}:
        return True
    if text in {"0", "false", "no", "否", "正常", "交易"}:
        return False
    return None


class EfinanceQuoteSource(QuoteSource):
    name = "efinance"

    def __init__(self, *, cache_ttl_seconds: float = 600):
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: tuple[float, pd.DataFrame] | None = None

    def _load(self) -> pd.DataFrame:
        now = time.time()
        if self._cache and now - self._cache[0] < self.cache_ttl_seconds:
            return self._cache[1]
        import efinance as ef

        df = ef.stock.get_realtime_quotes()
        self._cache = (now, df if df is not None else pd.DataFrame())
        return self._cache[1]

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        c = normalize_stock_code(code)
        df = self._load()
        if df is None or df.empty:
            return None
        code_col = "股票代码" if "股票代码" in df.columns else "code"
        row = df[df[code_col].astype(str).str.zfill(6) == c]
        if row.empty:
            return None
        r = row.iloc[0]
        name_col = "股票名称" if "股票名称" in df.columns else "name"
        return RealtimeQuote(
            code=c,
            source=self.name,
            name=str(r.get(name_col, "")) or None,
            price=_safe_float(r.get("最新价", r.get("price"))),
            change_pct=_safe_float(r.get("涨跌幅", r.get("pct_chg"))),
            change_amount=_safe_float(r.get("涨跌额", r.get("change"))),
            open_price=_safe_float(r.get("开盘", r.get("open"))),
            high=_safe_float(r.get("最高", r.get("high"))),
            low=_safe_float(r.get("最低", r.get("low"))),
            volume=_safe_int(r.get("成交量", r.get("volume"))),
            amount=_safe_float(r.get("成交额", r.get("amount"))),
            volume_ratio=_safe_float(r.get("量比", r.get("volume_ratio"))),
            turnover_rate=_safe_float(r.get("换手率", r.get("turnover_rate"))),
            pe_ratio=_safe_float(r.get("市盈率", r.get("pe_ratio"))),
            total_mv=_safe_float(r.get("总市值", r.get("total_mv"))),
            circ_mv=_safe_float(r.get("流通市值", r.get("circ_mv"))),
            asof=_provider_timestamp(
                r.get("更新时间", r.get("日期", r.get("date"))),
                r.get("时间", r.get("time")),
            ),
            market=_market_for_code(c),
            is_suspended=_safe_suspended(r.get("停牌")),
        )


class AkshareEMQuoteSource(QuoteSource):
    name = "akshare_em"

    def __init__(self, *, cache_ttl_seconds: float = 600):
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: tuple[float, pd.DataFrame] | None = None

    def _load(self) -> pd.DataFrame:
        now = time.time()
        if self._cache and now - self._cache[0] < self.cache_ttl_seconds:
            return self._cache[1]
        import akshare as ak

        df = ak.stock_zh_a_spot_em()
        self._cache = (now, df if df is not None else pd.DataFrame())
        return self._cache[1]

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        c = normalize_stock_code(code)
        df = self._load()
        if df is None or df.empty:
            return None
        row = df[df["代码"].astype(str).str.zfill(6) == c]
        if row.empty:
            return None
        r = row.iloc[0]
        return RealtimeQuote(
            code=c,
            source=self.name,
            name=str(r.get("名称", "")) or None,
            price=_safe_float(r.get("最新价")),
            change_pct=_safe_float(r.get("涨跌幅")),
            change_amount=_safe_float(r.get("涨跌额")),
            open_price=_safe_float(r.get("今开")),
            high=_safe_float(r.get("最高")),
            low=_safe_float(r.get("最低")),
            volume=_safe_int(r.get("成交量")),
            amount=_safe_float(r.get("成交额")),
            volume_ratio=_safe_float(r.get("量比")),
            turnover_rate=_safe_float(r.get("换手率")),
            pe_ratio=_safe_float(r.get("市盈率-动态")),
            pb_ratio=_safe_float(r.get("市净率")),
            total_mv=_safe_float(r.get("总市值")),
            circ_mv=_safe_float(r.get("流通市值")),
            asof=_provider_timestamp(
                r.get("更新时间", r.get("日期", r.get("date"))),
                r.get("时间", r.get("time")),
            ),
            market=_market_for_code(c),
            is_suspended=_safe_suspended(r.get("停牌")),
        )


class AkshareSinaQuoteSource(QuoteSource):
    name = "akshare_sina"

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        import requests

        c = normalize_stock_code(code)
        prefix = "sh" if c.startswith(("5", "6", "9")) else "sz"
        url = f"http://hq.sinajs.cn/list={prefix}{c}"
        resp = requests.get(url, timeout=10, **direct_requests_kwargs())
        resp.encoding = "gbk"
        text = resp.text.strip()
        if '=""' in text:
            return None
        start = text.find('"')
        end = text.rfind('"')
        if start < 0 or end <= start:
            return None
        fields = text[start + 1 : end].split(",")
        if len(fields) < 10:
            return None
        price = _safe_float(fields[3])
        pre_close = _safe_float(fields[2])
        change_amount = (price - pre_close) if (price is not None and pre_close not in (None, 0)) else None
        change_pct = (
            (change_amount / pre_close * 100)
            if (change_amount is not None and pre_close not in (None, 0))
            else None
        )
        return RealtimeQuote(
            code=c,
            source=self.name,
            name=fields[0] or None,
            price=price,
            pre_close=pre_close,
            change_amount=change_amount,
            change_pct=change_pct,
            open_price=_safe_float(fields[1]),
            high=_safe_float(fields[4]),
            low=_safe_float(fields[5]),
            volume=_safe_int(fields[8]),
            amount=_safe_float(fields[9]),
            asof=_provider_timestamp(
                fields[30] if len(fields) > 30 else None,
                fields[31] if len(fields) > 31 else None,
            ),
            market=_market_for_code(c),
        )


class TencentQuoteSource(QuoteSource):
    name = "tencent"

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        import requests

        c = normalize_stock_code(code)
        prefix = "sh" if c.startswith(("5", "6", "9")) else "sz"
        url = f"http://qt.gtimg.cn/q={prefix}{c}"
        resp = requests.get(url, timeout=10, **direct_requests_kwargs())
        resp.encoding = "gbk"
        text = resp.text.strip()
        if '=""' in text:
            return None
        start = text.find('"')
        end = text.rfind('"')
        if start < 0 or end <= start:
            return None
        fields = text[start + 1 : end].split("~")
        if len(fields) < 40:
            return None
        response_code = normalize_stock_code(fields[2]) if len(fields) > 2 else ""
        if response_code != c:
            return None
        return RealtimeQuote(
            code=c,
            source=self.name,
            name=fields[1] or None,
            price=_safe_float(fields[3]),
            pre_close=_safe_float(fields[4]),
            open_price=_safe_float(fields[5]),
            change_amount=_safe_float(fields[31]) if len(fields) > 31 else None,
            change_pct=_safe_float(fields[32]) if len(fields) > 32 else None,
            volume=(_safe_int(fields[6]) * 100) if len(fields) > 6 and _safe_int(fields[6]) is not None else None,
            turnover_rate=_safe_float(fields[38]) if len(fields) > 38 else None,
            volume_ratio=_safe_float(fields[49]) if len(fields) > 49 else None,
            pe_ratio=_safe_float(fields[39]) if len(fields) > 39 else None,
            pb_ratio=_safe_float(fields[46]) if len(fields) > 46 else None,
            total_mv=(
                _safe_float(fields[45]) * 100000000
                if len(fields) > 45 and _safe_float(fields[45]) is not None
                else None
            ),
            circ_mv=(
                _safe_float(fields[44]) * 100000000
                if len(fields) > 44 and _safe_float(fields[44]) is not None
                else None
            ),
            asof=_provider_timestamp(fields[30] if len(fields) > 30 else None),
            market=_market_for_code(c),
        )


class TushareQuoteSource(QuoteSource):
    name = "tushare"

    def __init__(self, token: Optional[str] = None):
        self.token = token
        self._available = False
        self._ts = None
        try:
            import tushare as ts

            if token:
                ts.set_token(token)
            self._ts = ts
            self._available = True
        except Exception:
            self._available = False

    def get_quote(self, code: str) -> Optional[RealtimeQuote]:
        if not self._available or self._ts is None:
            return None
        c = normalize_stock_code(code)
        try:
            df = self._ts.get_realtime_quotes(c)
            if df is None or df.empty:
                return None
            r = df.iloc[0]
            price = _safe_float(r.get("price"))
            pre_close = _safe_float(r.get("pre_close"))
            change_amount = (price - pre_close) if (price is not None and pre_close not in (None, 0)) else None
            change_pct = (
                (change_amount / pre_close * 100)
                if (change_amount is not None and pre_close not in (None, 0))
                else None
            )
            return RealtimeQuote(
                code=c,
                source=self.name,
                name=r.get("name"),
                price=price,
                pre_close=pre_close,
                change_amount=change_amount,
                change_pct=change_pct,
                open_price=_safe_float(r.get("open")),
                high=_safe_float(r.get("high")),
                low=_safe_float(r.get("low")),
                volume=_safe_int(r.get("volume")),
                amount=_safe_float(r.get("amount")),
                asof=_provider_timestamp(r.get("date"), r.get("time")),
                market=_market_for_code(c),
                is_suspended=_safe_suspended(r.get("suspended")),
            )
        except Exception:
            return None


class RealtimeFetcherManager:
    _SUPPLEMENT_FIELDS = [
        "open_price",
        "pre_close",
        "high",
        "low",
        "volume_ratio",
        "turnover_rate",
        "pe_ratio",
        "pb_ratio",
        "total_mv",
        "circ_mv",
        "amount",
    ]

    def __init__(
        self,
        sources: Sequence[QuoteSource],
        *,
        enable_circuit_breaker: bool = True,
        circuit_fail_threshold: int = 3,
        circuit_cooldown_seconds: float = 120.0,
        supplement_missing_fields: bool = True,
        supplement_max_sources: int = 1,
        quote_cache_ttl_seconds: float = 30.0,
        bypass_proxy: bool = True,
    ):
        self.sources = list(sources)
        self.supplement_missing_fields = supplement_missing_fields
        self.supplement_max_sources = max(0, int(supplement_max_sources))
        self.quote_cache_ttl_seconds = max(0.0, float(quote_cache_ttl_seconds))
        self.bypass_proxy = bool(bypass_proxy)
        self._cache: dict[str, tuple[float, RealtimeQuote]] = {}
        self._breaker = (
            CircuitBreaker(
                fail_threshold=circuit_fail_threshold,
                cooldown_seconds=circuit_cooldown_seconds,
            )
            if enable_circuit_breaker
            else None
        )

    def get_quote(
        self,
        code: str,
        *,
        required_fields: set[str] | None = None,
    ) -> Optional[RealtimeQuote]:
        c = normalize_stock_code(code)
        cached = self._cache_get(c)
        if cached is not None and self._has_required_fields(cached, required_fields):
            return cached
        return self._fetch_quote(c, required_fields=required_fields)

    def _fetch_quote(
        self,
        code: str,
        *,
        required_fields: set[str] | None = None,
    ) -> Optional[RealtimeQuote]:
        primary: Optional[RealtimeQuote] = None
        supplement_count = 0
        for src in self.sources:
            if self._breaker and not self._breaker.is_available(src.name):
                logger.warning("[realtime/%s] 熔断中，跳过 %s", src.name, code)
                continue
            try:
                q = src.get_quote(code)
                usable = q is not None and (
                    q.has_basic_data()
                    or (
                        bool(required_fields)
                        and self._has_required_fields(q, required_fields)
                    )
                )
                if not usable:
                    raise RuntimeError("empty")
                if self._breaker:
                    self._breaker.record_success(src.name)
                if primary is None:
                    primary = q
                    if (
                        not self.supplement_missing_fields
                        and self._has_required_fields(primary, required_fields)
                    ) or not self._need_supplement(primary, required_fields):
                        self._cache_set(code, primary)
                        return primary
                    continue
                must_continue = not self._has_required_fields(primary, required_fields)
                if self.supplement_missing_fields and (
                    supplement_count < self.supplement_max_sources or must_continue
                ):
                    supplement_count += 1
                    merged = self._merge(primary, q)
                    if merged:
                        logger.info(
                            "[realtime/%s] %s 补齐字段: %s", src.name, code, ",".join(merged)
                        )
                    if not self._need_supplement(primary, required_fields):
                        break
            except Exception as e:
                if self._breaker:
                    self._breaker.record_failure(src.name)
                if primary is None:
                    logger.warning("[realtime/%s] %s 失败: %s", src.name, code, e)
                else:
                    logger.debug("[realtime/%s] %s 补字段失败: %s", src.name, code, e)
                continue
        if primary is not None:
            self._cache_set(code, primary)
            return primary
        logger.warning("[realtime] %s 所有源均未拿到现价", code)
        return None

    def get_quotes(
        self,
        codes: Sequence[str],
        *,
        required_fields: set[str] | None = None,
    ) -> list[RealtimeQuote]:
        out: list[RealtimeQuote] = []
        with domestic_network_session(enabled=self.bypass_proxy):
            for code in codes:
                q = self.get_quote(code, required_fields=required_fields)
                if q is not None:
                    out.append(q)
        return out

    def _cache_get(self, code: str) -> Optional[RealtimeQuote]:
        if self.quote_cache_ttl_seconds <= 0:
            return None
        row = self._cache.get(code)
        if not row:
            return None
        ts, quote = row
        if time.time() - ts > self.quote_cache_ttl_seconds:
            self._cache.pop(code, None)
            return None
        return RealtimeQuote(**quote.to_dict())

    def _cache_set(self, code: str, quote: RealtimeQuote) -> None:
        if self.quote_cache_ttl_seconds <= 0:
            return
        self._cache[code] = (time.time(), RealtimeQuote(**quote.to_dict()))

    @staticmethod
    def _field_present(q: RealtimeQuote, field_name: str) -> bool:
        value = getattr(q, field_name, None)
        if field_name in {"open_price", "pre_close", "high", "low", "price"}:
            return value is not None and not pd.isna(value) and float(value) > 0
        return value is not None

    def _has_required_fields(
        self,
        q: RealtimeQuote,
        required_fields: set[str] | None,
    ) -> bool:
        return all(self._field_present(q, f) for f in (required_fields or set()))

    def _need_supplement(
        self,
        q: RealtimeQuote,
        required_fields: set[str] | None = None,
    ) -> bool:
        for f in set(self._SUPPLEMENT_FIELDS) | set(required_fields or set()):
            if not self._field_present(q, f):
                return True
        return False

    def _merge(self, primary: RealtimeQuote, secondary: RealtimeQuote) -> list[str]:
        merged: list[str] = []
        for f in self._SUPPLEMENT_FIELDS:
            if getattr(primary, f) is None and getattr(secondary, f) is not None:
                setattr(primary, f, getattr(secondary, f))
                merged.append(f)
        return merged

    def get_open_quotes(
        self,
        codes: Sequence[str],
        trade_date: str | pd.Timestamp,
        *,
        earliest_time: str = "09:30:00",
        min_confirmations: int = 1,
        absolute_tolerance: float = 0.01,
        relative_tolerance: float = 0.001,
    ) -> list[OpenQuote]:
        """获取可审计今开报价；绕过普通缓存，且绝不以现价替代今开。"""
        trade_day = pd.Timestamp(trade_date).normalize()
        earliest = datetime_time.fromisoformat(earliest_time)
        out: list[OpenQuote] = []
        with domestic_network_session(enabled=self.bypass_proxy):
            for raw_code in codes:
                code = normalize_stock_code(raw_code)
                candidates: list[RealtimeQuote] = []
                suspended_sources: list[str] = []
                rejected: list[str] = []
                for src in self.sources:
                    if self._breaker and not self._breaker.is_available(src.name):
                        rejected.append(f"{src.name}:circuit_open")
                        continue
                    fetched = False
                    try:
                        q = src.get_quote(code)
                        if q is None:
                            raise RuntimeError("empty")
                        fetched = True
                        if normalize_stock_code(q.code) != code:
                            raise RuntimeError("code_mismatch")
                        if q.market and q.market.upper() != _market_for_code(code):
                            raise RuntimeError("market_mismatch")
                        if q.is_suspended is True:
                            suspended_sources.append(src.name)
                            if self._breaker:
                                self._breaker.record_success(src.name)
                            continue
                        if q.asof is None:
                            raise RuntimeError("provider_timestamp_missing")
                        asof = pd.Timestamp(q.asof)
                        if asof.normalize() != trade_day:
                            raise RuntimeError(f"stale:{asof}")
                        if asof.time() < earliest:
                            raise RuntimeError(f"too_early:{asof}")
                        if q.open_price is None or pd.isna(q.open_price) or q.open_price <= 0:
                            raise RuntimeError("open_missing")
                        candidates.append(q)
                        if self._breaker:
                            self._breaker.record_success(src.name)
                    except Exception as exc:
                        rejected.append(f"{src.name}:{exc}")
                        # 熔断器只统计连接/空响应故障；旧缓存、开盘价尚未
                        # 更新等数据状态必须允许下一轮重试恢复。
                        if self._breaker and not fetched:
                            self._breaker.record_failure(src.name)

                if not candidates:
                    # 任一可信来源明确标记停牌即可归类为停牌；其他源缺数不应
                    # 把明确停牌误报为系统故障。
                    suspended = bool(suspended_sources)
                    out.append(
                        OpenQuote(
                            code=code,
                            trade_date=trade_day.strftime("%Y-%m-%d"),
                            status="suspended" if suspended else "data_error",
                            is_suspended=suspended,
                            fallback_sources=suspended_sources,
                            message=";".join(rejected) or "explicitly_suspended",
                        )
                    )
                    continue

                prices = [float(q.open_price) for q in candidates]
                reference = prices[0]
                tolerance = max(
                    float(absolute_tolerance),
                    abs(reference) * float(relative_tolerance),
                )
                if max(prices) - min(prices) > tolerance:
                    out.append(
                        OpenQuote(
                            code=code,
                            trade_date=trade_day.strftime("%Y-%m-%d"),
                            status="source_conflict",
                            fallback_sources=[q.source for q in candidates],
                            message=",".join(
                                f"{q.source}={q.open_price}" for q in candidates
                            ),
                        )
                    )
                    continue

                primary = candidates[0]
                confirmed = len(candidates) >= max(1, int(min_confirmations))
                out.append(
                    OpenQuote(
                        code=code,
                        trade_date=trade_day.strftime("%Y-%m-%d"),
                        open_price=reference if confirmed else None,
                        status="verified" if confirmed else "insufficient_confirmation",
                        price_source=primary.source,
                        price_asof=pd.Timestamp(primary.asof),
                        open_verified=confirmed,
                        fallback_sources=[q.source for q in candidates[1:]],
                        message=";".join(rejected),
                    )
                )
        return out


def build_realtime_manager(
    *,
    source_priority: str = DEFAULT_REALTIME_PRIORITY,
    tushare_token: Optional[str] = None,
    enable_circuit_breaker: bool = True,
    circuit_fail_threshold: int = 3,
    circuit_cooldown_seconds: float = 120.0,
    supplement_missing_fields: bool = True,
    supplement_max_sources: int = 1,
    quote_cache_ttl_seconds: float = 30.0,
    source_cache_ttl_seconds: float = 600.0,
    bypass_proxy: bool = True,
) -> RealtimeFetcherManager:
    source_map: dict[str, QuoteSource] = {
        "tencent": TencentQuoteSource(),
        "akshare_qq": TencentQuoteSource(),
        "akshare_sina": AkshareSinaQuoteSource(),
        "efinance": EfinanceQuoteSource(cache_ttl_seconds=source_cache_ttl_seconds),
        "akshare_em": AkshareEMQuoteSource(cache_ttl_seconds=source_cache_ttl_seconds),
        "tushare": TushareQuoteSource(token=tushare_token),
    }
    ordered = normalize_realtime_priority(source_priority, tushare_token=tushare_token)
    keys = [k.strip().lower() for k in ordered.split(",") if k.strip()]
    sources: list[QuoteSource] = []
    for k in keys:
        s = source_map.get(k)
        if s and all(existing.name != s.name for existing in sources):
            sources.append(s)
    if not sources:
        sources = [TencentQuoteSource(), AkshareSinaQuoteSource(), EfinanceQuoteSource()]
    return RealtimeFetcherManager(
        sources=sources,
        enable_circuit_breaker=enable_circuit_breaker,
        circuit_fail_threshold=circuit_fail_threshold,
        circuit_cooldown_seconds=circuit_cooldown_seconds,
        supplement_missing_fields=supplement_missing_fields,
        supplement_max_sources=supplement_max_sources,
        quote_cache_ttl_seconds=quote_cache_ttl_seconds,
        bypass_proxy=bypass_proxy,
    )
