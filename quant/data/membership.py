"""指数历史成分的 point-in-time 证据、原子落盘与校验。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable

import pandas as pd

from .codes import normalize_stock_code

MEMBERSHIP_EVIDENCE_SCHEMA_VERSION = 1
MEMBERSHIP_COLUMNS = ("date", "code", "membership_source")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def membership_receipt_path(panel_path: str | Path) -> Path:
    panel = Path(panel_path)
    return panel.with_name(f"{panel.stem}.receipt.json")


def normalize_membership_panel(
    frame: pd.DataFrame,
    *,
    provider: str,
    min_members_per_session: int = 1,
    max_members_per_session: int = 2_000,
) -> pd.DataFrame:
    """规范化 PIT 成分矩阵并拒绝重复、空日和异常截面。"""
    missing = sorted(set(MEMBERSHIP_COLUMNS) - set(frame.columns))
    if missing:
        raise ValueError("membership panel 缺少列: " + ", ".join(missing))
    result = frame[list(MEMBERSHIP_COLUMNS)].copy()
    result["date"] = pd.to_datetime(
        result["date"], errors="coerce"
    ).dt.normalize()
    if result["date"].isna().any():
        raise ValueError("membership panel date 含无效值")
    result["code"] = result["code"].astype(str).map(normalize_stock_code)
    result["membership_source"] = (
        result["membership_source"].fillna("").astype(str).str.strip()
    )
    if result["membership_source"].eq("").any():
        raise ValueError("membership_source 不得为空")
    sources = set(result["membership_source"])
    if sources != {str(provider).strip()}:
        raise ValueError(
            "membership_source 与 provider 不一致: "
            + ", ".join(sorted(sources))
        )
    duplicated = result.duplicated(["date", "code"], keep=False)
    if duplicated.any():
        raise ValueError(
            "membership panel 存在重复 date+code: "
            f"{int(duplicated.sum())} 行"
        )
    counts = result.groupby("date", sort=True)["code"].nunique()
    if counts.empty:
        raise ValueError("membership panel 不能为空")
    invalid = counts[
        (counts < int(min_members_per_session))
        | (counts > int(max_members_per_session))
    ]
    if len(invalid):
        date = pd.Timestamp(invalid.index[0]).strftime("%Y-%m-%d")
        raise ValueError(
            f"membership panel {date} 成分数异常: {int(invalid.iloc[0])}"
        )
    return result.sort_values(["date", "code"]).reset_index(drop=True)


def build_membership_panel(
    sessions: Iterable[Any],
    *,
    query: Callable[[str], Iterable[str]],
    provider: str,
    min_members_per_session: int = 1,
    max_members_per_session: int = 2_000,
) -> pd.DataFrame:
    """逐交易日查询历史成分；不在观测日之间推断成员关系。"""
    dates = pd.DatetimeIndex(pd.to_datetime(list(sessions))).normalize()
    dates = dates.drop_duplicates().sort_values()
    if dates.empty:
        raise ValueError("membership sessions 不能为空")
    rows: list[dict[str, Any]] = []
    for session in dates:
        codes = sorted(
            {
                normalize_stock_code(str(code))
                for code in query(session.strftime("%Y-%m-%d"))
                if str(code).strip()
            }
        )
        if not (
            int(min_members_per_session)
            <= len(codes)
            <= int(max_members_per_session)
        ):
            raise ValueError(
                f"{session.date()} 历史成分数异常: {len(codes)}"
            )
        rows.extend(
            {
                "date": session,
                "code": code,
                "membership_source": str(provider),
            }
            for code in codes
        )
    return normalize_membership_panel(
        pd.DataFrame(rows),
        provider=provider,
        min_members_per_session=min_members_per_session,
        max_members_per_session=max_members_per_session,
    )


def atomic_write_membership_panel(
    path: str | Path,
    panel: pd.DataFrame,
) -> Path:
    """原子写入可断点续跑的 panel；本函数不宣称证据已经完整。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(fd)
    temporary = Path(raw)
    try:
        panel.to_parquet(temporary, index=False)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def write_membership_evidence(
    panel_path: str | Path,
    *,
    panel: pd.DataFrame,
    universe: str,
    provider: str,
    endpoint: str,
    expected_sessions: Iterable[Any],
    min_members_per_session: int,
    max_members_per_session: int,
    receipt_path: str | Path | None = None,
) -> tuple[Path, Path]:
    """写出完整 PIT panel 和与其内容哈希绑定的收据。"""
    target = Path(panel_path)
    receipt = (
        Path(receipt_path)
        if receipt_path is not None
        else membership_receipt_path(target)
    )
    if target.resolve().parent != receipt.resolve().parent:
        raise ValueError("membership panel 与 receipt 必须位于同一目录")
    normalized = normalize_membership_panel(
        panel,
        provider=provider,
        min_members_per_session=min_members_per_session,
        max_members_per_session=max_members_per_session,
    )
    sessions = pd.DatetimeIndex(
        pd.to_datetime(list(expected_sessions))
    ).normalize().drop_duplicates().sort_values()
    observed = pd.DatetimeIndex(
        normalized["date"].drop_duplicates().sort_values()
    )
    if not observed.equals(sessions):
        missing = sessions.difference(observed)
        extra = observed.difference(sessions)
        raise ValueError(
            "membership sessions 不完整: "
            f"missing={len(missing)}, extra={len(extra)}"
        )
    atomic_write_membership_panel(target, normalized)
    counts = normalized.groupby("date")["code"].nunique()
    stable: dict[str, Any] = {
        "schema_version": MEMBERSHIP_EVIDENCE_SCHEMA_VERSION,
        "membership_mode": "point_in_time",
        "complete": True,
        "universe": str(universe),
        "provider": str(provider),
        "endpoint": str(endpoint),
        "requested_start": sessions.min().strftime("%Y-%m-%d"),
        "requested_end": sessions.max().strftime("%Y-%m-%d"),
        "session_count": int(len(sessions)),
        "sessions_sha256": _canonical_sha256(
            [value.strftime("%Y-%m-%d") for value in sessions]
        ),
        "row_count": int(len(normalized)),
        "union_code_count": int(normalized["code"].nunique()),
        "min_members_per_session": int(counts.min()),
        "max_members_per_session": int(counts.max()),
        "artifact_file": target.name,
        "artifact_sha256": _file_sha256(target),
        "source_lineage_ratio": float(
            normalized["membership_source"].ne("").mean()
        ),
        "query_grain": "one_snapshot_per_trading_session",
        "inter_session_inference": False,
    }
    stable["evidence_sha256"] = _canonical_sha256(stable)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(
        prefix=f".{receipt.name}.",
        suffix=".tmp",
        dir=receipt.parent,
    )
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                stable,
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, receipt)
    finally:
        temporary.unlink(missing_ok=True)
    return target, receipt


def load_membership_evidence(
    panel_path: str | Path,
    *,
    receipt_path: str | Path | None = None,
    expected_universe: str | None = None,
    expected_provider: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """校验收据、自身哈希和 panel 内容后返回 PIT 成分矩阵。"""
    target = Path(panel_path)
    receipt_file = (
        Path(receipt_path)
        if receipt_path is not None
        else membership_receipt_path(target)
    )
    try:
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except json.JSONDecodeError as exc:
        raise ValueError("membership receipt 不是有效 JSON") from exc
    if not isinstance(receipt, dict):
        raise ValueError("membership receipt 必须是 JSON object")
    if (
        receipt.get("schema_version")
        != MEMBERSHIP_EVIDENCE_SCHEMA_VERSION
        or receipt.get("membership_mode") != "point_in_time"
        or receipt.get("complete") is not True
    ):
        raise ValueError("membership receipt 未声明完整 point_in_time 证据")
    unsigned = {
        key: value for key, value in receipt.items()
        if key != "evidence_sha256"
    }
    if receipt.get("evidence_sha256") != _canonical_sha256(unsigned):
        raise ValueError("membership receipt evidence_sha256 不匹配")
    if expected_universe and receipt.get("universe") != expected_universe:
        raise ValueError("membership universe 与配置不一致")
    if expected_provider and receipt.get("provider") != expected_provider:
        raise ValueError("membership provider 与配置不一致")
    artifact_file = str(receipt.get("artifact_file", ""))
    if Path(artifact_file).name != artifact_file or artifact_file != target.name:
        raise ValueError("membership receipt artifact_file 不安全或不匹配")
    if not target.is_file() or _file_sha256(target) != receipt.get(
        "artifact_sha256"
    ):
        raise ValueError("membership panel 缺失或 SHA-256 不匹配")
    panel = pd.read_parquet(target)
    normalized = normalize_membership_panel(
        panel,
        provider=str(receipt["provider"]),
        min_members_per_session=int(receipt["min_members_per_session"]),
        max_members_per_session=int(receipt["max_members_per_session"]),
    )
    sessions = pd.DatetimeIndex(
        normalized["date"].drop_duplicates().sort_values()
    )
    if len(sessions) != int(receipt["session_count"]):
        raise ValueError("membership session_count 与 panel 不一致")
    if _canonical_sha256(
        [value.strftime("%Y-%m-%d") for value in sessions]
    ) != receipt.get("sessions_sha256"):
        raise ValueError("membership sessions_sha256 与 panel 不一致")
    if len(normalized) != int(receipt["row_count"]):
        raise ValueError("membership row_count 与 panel 不一致")
    return normalized, receipt


def membership_union_codes(panel: pd.DataFrame) -> list[str]:
    normalized = normalize_membership_panel(
        panel,
        provider=str(panel["membership_source"].iloc[0]),
    )
    return sorted(normalized["code"].unique().tolist())


def apply_point_in_time_membership(
    prices: pd.DataFrame,
    membership: pd.DataFrame,
) -> pd.DataFrame:
    """按同日成分过滤日线矩阵；禁止用当前成分回填历史。"""
    required_prices = {"date", "code"}
    missing_prices = sorted(required_prices - set(prices.columns))
    if missing_prices:
        raise ValueError(
            "prices 缺少 PIT membership 合并列: "
            + ", ".join(missing_prices)
        )
    provider_values = membership.get("membership_source")
    if provider_values is None or provider_values.empty:
        raise ValueError("membership panel 不能为空")
    panel = normalize_membership_panel(
        membership,
        provider=str(provider_values.iloc[0]),
    )
    left = prices.copy()
    left["date"] = pd.to_datetime(left["date"]).dt.normalize()
    left["code"] = left["code"].astype(str).map(normalize_stock_code)
    if left.duplicated(["date", "code"]).any():
        raise ValueError("prices 在 PIT membership 合并前存在重复 date+code")
    result = left.merge(
        panel,
        on=["date", "code"],
        how="inner",
        validate="one_to_one",
    )
    return result.sort_values(["date", "code"]).reset_index(drop=True)


__all__ = [
    "MEMBERSHIP_COLUMNS",
    "MEMBERSHIP_EVIDENCE_SCHEMA_VERSION",
    "atomic_write_membership_panel",
    "apply_point_in_time_membership",
    "build_membership_panel",
    "load_membership_evidence",
    "membership_receipt_path",
    "membership_union_codes",
    "normalize_membership_panel",
    "write_membership_evidence",
]
