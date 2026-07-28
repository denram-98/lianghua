"""数据质量预检（盘前统一实现）。"""

from __future__ import annotations



from typing import Optional



import pandas as pd



from quant.data import REQUIRED_COLUMNS, signal_reference_trading_day





def prices_through_signal_day(

    prices: pd.DataFrame,

    on_or_before: Optional[pd.Timestamp | str] = None,

) -> pd.DataFrame:

    """裁剪到盘前信号截止日（上一已收盘交易日，不含当日盘中 bar）。"""

    end = signal_reference_trading_day(on_or_before)

    out = prices.copy()

    out["date"] = pd.to_datetime(out["date"])

    return out[out["date"] <= end]





def precheck_data(
    prices: pd.DataFrame,
    *,
    skip_staleness: bool = False,
    require_financials: bool = False,
    min_financial_coverage: float = 0.80,
    min_financial_metrics: int = 3,
) -> list[str]:

    errors: list[str] = []

    if prices.empty:

        errors.append("数据为空")

        return errors



    prices = prices.copy()

    prices["date"] = pd.to_datetime(prices["date"])

    signal_day = signal_reference_trading_day()

    n_universe = prices["code"].nunique()



    if not skip_staleness:

        n_on_signal = prices[prices["date"] == signal_day]["code"].nunique()

        if n_on_signal == 0:

            errors.append(f"缺少信号日 {signal_day.date()} 行情")

        elif n_on_signal < n_universe:

            errors.append(

                f"信号日 {signal_day.date()} 行情不完整: {n_on_signal}/{n_universe} 只"

            )

        latest = prices["date"].max()

        if latest < signal_day:

            errors.append(

                f"最新数据 {latest.date()} 早于信号日 {signal_day.date()}"

            )



    # 仅检查行情/元数据必填列；财务列（roe 等）为可选，季报 PIT 对齐后历史空值正常
    check_cols = [c for c in REQUIRED_COLUMNS if c in prices.columns]
    if not check_cols:
        errors.append("缺少必填行情列")
        return errors

    miss_by_col = prices[check_cols].isnull().mean()
    miss_rate = float(miss_by_col.max())
    if miss_rate > 0.05:
        worst = miss_by_col.idxmax()
        errors.append(
            f"必填字段缺失率超过 5% ({worst}={miss_rate:.2%})"
        )

    if require_financials:
        from quant.data.financials import validate_financial_coverage

        errors.extend(
            validate_financial_coverage(
                prices,
                min_latest_coverage=min_financial_coverage,
                min_metrics_per_stock=min_financial_metrics,
                require_lineage=True,
            )
        )

    return errors

