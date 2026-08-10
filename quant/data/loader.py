"""数据加载抽象层（生产版，仅保留真实数据入口）。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

REQUIRED_COLUMNS = [
    "date", "code", "open", "high", "low", "close", "volume", "amount",
    "adj_factor", "is_suspended", "is_st", "industry",
]


class DataLoader:
    """抽象基类。"""

    def load_prices(
        self,
        start: str | pd.Timestamp,
        end: str | pd.Timestamp | None = None,
        universe: Optional[Iterable[str]] = None,
    ) -> pd.DataFrame:
        raise NotImplementedError


@dataclass
class CSVLoader(DataLoader):
    """从本地目录加载 long-form 行情数据。"""

    data_dir: str | Path
    filename: str = "prices.parquet"

    def load_prices(
        self,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        universe: Optional[Iterable[str]] = None,
    ) -> pd.DataFrame:
        data_dir = Path(self.data_dir)
        configured = Path(str(self.filename))
        if configured.name != str(self.filename):
            raise ValueError("CSVLoader filename 必须是安全文件名")
        parquet = data_dir / configured
        csv = data_dir / configured.with_suffix(".csv")
        if parquet.exists():
            df = pd.read_parquet(parquet)
        elif csv.exists():
            df = pd.read_csv(csv, parse_dates=["date"])
        else:
            raise FileNotFoundError(
                f"No {parquet.name}/{csv.name} under {data_dir}"
            )

        missing = set(REQUIRED_COLUMNS) - set(df.columns)
        if missing:
            raise ValueError(f"Loader missing columns: {missing}")

        if start is not None:
            df = df[df["date"] >= pd.Timestamp(start)]
        if end is not None:
            df = df[df["date"] <= pd.Timestamp(end)]
        if universe is not None:
            df = df[df["code"].isin(set(universe))]
        return df.reset_index(drop=True)
