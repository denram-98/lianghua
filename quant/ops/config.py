"""加载 final work/config/ops.yaml（兼容层，实现见 quant.common.config）。"""

from __future__ import annotations



from quant.common.config import (

    get_fw_root,

    get_repo_root,

    load_ops_config,

    resolve_repo_path,

)



__all__ = [

    "get_repo_root",

    "get_fw_root",

    "load_ops_config",

    "resolve_repo_path",

]

