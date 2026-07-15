"""一次性检查 Tushare Token 是否已配置（不打印完整 Token）。

运行：python scripts/_check_tushare_token.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def mask(token: str | None) -> str:
    if not token:
        return "未设置"
    t = str(token).strip()
    if not t or t.lower() in ("null", "your_token_here", "your_token"):
        return "未设置（占位符或空）"
    return f"已设置（长度 {len(t)}，前缀 {t[:4]}***）"


def main() -> None:
    cfg_path = ROOT / "config" / "data.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    yaml_token = cfg.get("tushare_token")
    env_token = os.environ.get("TUSHARE_TOKEN") or os.environ.get("TUSHARE_PRO_TOKEN")
    dotenv = ROOT / ".env"
    dotenv_exists = dotenv.exists()

    print("=== Tushare Token 检查 ===")
    print(f"config/data.yaml  tushare_token: {mask(yaml_token)}")
    print(f"环境变量          TUSHARE_TOKEN: {mask(env_token)}")
    print(f"环境变量          TUSHARE_PRO_TOKEN: {mask(os.environ.get('TUSHARE_PRO_TOKEN'))}")
    print(f".env 文件存在: {dotenv_exists}")
    if dotenv_exists:
        print("  （注意：项目未自动加载 .env，需手动 set/export 或使用 python-dotenv）")

    from quant.data.fetchers import resolve_tushare_token

    resolved = resolve_tushare_token(yaml_token)
    print(f"最终生效 Token (resolve_tushare_token): {mask(resolved)}")

    try:
        from quant.data.fetchers import TushareSource

        src = TushareSource(token=yaml_token)
        print(f"TushareSource.available: {src.available}")
    except Exception as e:
        print(f"TushareSource 初始化异常: {e}")

    if resolved:
        print("\n结论: Token 已配置，Tushare 数据源可用。")
    else:
        print("\n结论: Token 未配置，将自动跳过 Tushare，使用 AkShare / efinance。")


if __name__ == "__main__":
    main()
