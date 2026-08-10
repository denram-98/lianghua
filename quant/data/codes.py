"""证券代码规范化（借鉴多源行情项目的输入边界处理）。"""
from __future__ import annotations


def normalize_stock_code(stock_code: str) -> str:
    """将 SH600519 / 600519.SH 等格式统一为 6 位数字代码（A 股）。"""
    code = (stock_code or "").strip()
    upper = code.upper()

    if upper.startswith(("SH", "SZ", "BJ")) and "." not in code:
        candidate = code[2:]
        if candidate.isdigit() and len(candidate) in (5, 6):
            return candidate.zfill(6)

    if "." in code:
        base, suffix = code.rsplit(".", 1)
        if base.upper() in ("SH", "SZ", "BJ") and suffix.isdigit():
            return suffix.zfill(6)
        if suffix.upper() in ("SH", "SZ", "SS", "BJ") and base.isdigit():
            return base.zfill(6)

    if code.isdigit():
        return code.zfill(6)
    return code


def is_a_share_code(code: str) -> bool:
    c = normalize_stock_code(code)
    return len(c) == 6 and c.isdigit()


def to_tushare_code(stock_code: str) -> str:
    """将代码转为 Tushare ts_code（如 600519.SH）。"""
    c = normalize_stock_code(stock_code)
    if "." in (stock_code or ""):
        return stock_code.strip().upper()
    if c.startswith(("600", "601", "603", "688", "5", "9")):
        return f"{c}.SH"
    if c.startswith(("000", "001", "002", "003", "300", "301")):
        return f"{c}.SZ"
    if c.startswith(("8", "4", "92")):
        return f"{c}.BJ"
    return f"{c}.SZ"


def exchange_prefix(code: str) -> str:
    """返回 akshare 部分接口所需的市场前缀。"""
    c = normalize_stock_code(code)
    if c.startswith(("5", "6", "9")):
        return "sh"
    if c.startswith(("0", "1", "2", "3")):
        return "sz"
    if c.startswith(("8", "4", "92")):
        return "bj"
    return "sz"


def to_baostock_code(stock_code: str) -> str:
    """将代码转为 BaoStock 格式（如 sh.600519）。"""
    c = normalize_stock_code(stock_code)
    return f"{exchange_prefix(c)}.{c}"
