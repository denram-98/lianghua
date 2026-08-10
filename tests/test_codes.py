from quant.data.codes import normalize_stock_code, is_a_share_code, exchange_prefix, to_tushare_code


def test_normalize_prefix_suffix():
    assert normalize_stock_code("SH600519") == "600519"
    assert normalize_stock_code("600519.SH") == "600519"
    assert normalize_stock_code("sh.600519") == "600519"
    assert normalize_stock_code("sz.000001") == "000001"
    assert normalize_stock_code("000001") == "000001"


def test_is_a_share():
    assert is_a_share_code("600519")
    assert not is_a_share_code("AAPL")


def test_exchange_prefix():
    assert exchange_prefix("600519") == "sh"
    assert exchange_prefix("000001") == "sz"


def test_to_tushare_code():
    assert to_tushare_code("600519") == "600519.SH"
    assert to_tushare_code("000001") == "000001.SZ"
