"""shared/params.py — 可调参数的唯一读取入口

**为什么有这一层**：诊断阈值、三比值查表这些**要按现场标定的数值**原先散在
五个 .py 文件里，调一次参数就要改代码、重新冻结可执行文件。现在统一放在
`config/dga_params.json`，改配置即可，代码不动。

★参数只有一份★ `NORMAL_BAND` 曾经在 recall_first_triage.py 和
test_dga_2321_improved.py 里各存一份 —— 两份数值一旦分叉，测试会"通过"，
而生产判别用的是另一套，这类错误不会有任何报错。所以一切参数走这里，
不允许在别处再写字面量。

查找顺序（第一个存在的生效）：
    1. 环境变量 DGA_PARAMS 指定的路径
    2. <仓库根>/config/dga_params.json
环境变量是给现场留的口子：不改仓库内容也能换一套参数。
"""
import json
import sys
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.Lock()
_CACHE: Optional[Dict[str, Any]] = None

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_PATH = os.path.join(_REPO_ROOT, "config", "dga_params.json")


def params_path() -> str:
    """参数文件位置。

    ★冻结后 __file__ 不能用★ PyInstaller --onefile 会把代码解压到临时目录，
    那里的 `../config/` 根本不存在 —— 源码跑得好好的，打成可执行文件一跑就
    FileNotFoundError。所以冻结态改为在**可执行文件同级**找 etc/dga_params.json，
    由实施包的 run.sh 摆好。
    """
    env = os.environ.get("DGA_PARAMS")
    if env:
        return env
    if getattr(sys, "frozen", False):          # PyInstaller 运行态
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        for cand in (os.path.join(exe_dir, "etc", "dga_params.json"),
                     os.path.join(exe_dir, "dga_params.json"),
                     os.path.join(os.path.dirname(exe_dir), "etc", "dga_params.json")):
            if os.path.isfile(cand):
                return cand
        return os.path.join(exe_dir, "etc", "dga_params.json")   # 报错时给出期望位置
    return _DEFAULT_PATH


def load(force: bool = False) -> Dict[str, Any]:
    """读取参数文件。进程内缓存，force=True 强制重读（现场热调参用）。"""
    global _CACHE
    with _LOCK:
        if _CACHE is not None and not force:
            return _CACHE
        path = params_path()
        if not os.path.isfile(path):
            # ★不静默退回内置默认值★ 那会让"我改了配置"和"配置根本没被读到"
            # 表现完全一样，是最难查的一类错误。
            raise FileNotFoundError(
                f"找不到参数文件 {path}；可用环境变量 DGA_PARAMS 指定其他路径")
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        _validate(cfg, path)
        _CACHE = cfg
        return cfg


def _validate(cfg: Dict[str, Any], path: str) -> None:
    """只校验**漏报相关**的关键项，缺失即报错而不是给默认值。"""
    for sect in ("iec60599", "recall_gate"):
        if sect not in cfg:
            raise ValueError(f"{path} 缺少必需段 [{sect}]")
    rules = cfg["iec60599"].get("fault_rules")
    if not rules:
        raise ValueError(f"{path} 的 iec60599.fault_rules 为空——三比值判别会全部落空")
    for r in rules:
        for k in ("code", "c2h2_c2h4", "ch4_h2", "c2h4_c2h6"):
            if k not in r:
                raise ValueError(f"{path} fault_rules 某条缺字段 {k}: {r}")
    band = cfg["recall_gate"].get("normal_band") or {}
    missing = {"H2", "CH4", "C2H6", "C2H4", "C2H2"} - set(band)
    if missing:
        # 五种特征气体的正常带缺一个，对应气体就永远不会触发闸门 = 漏报通道
        raise ValueError(f"{path} normal_band 缺少特征气体 {sorted(missing)}")


# ── 便捷读取 ────────────────────────────────────────────────────────────────
def fault_rules() -> List[Tuple[str, tuple, tuple, tuple]]:
    """还原成代码里原来的 (code, 区间, 区间, 区间) 元组形式。

    ★保持原结构★ 调用方的匹配逻辑一行都不用改，迁移只换数据来源。
    """
    out = []
    for r in load()["iec60599"]["fault_rules"]:
        out.append((r["code"],
                    tuple(r["c2h2_c2h4"]),
                    tuple(r["ch4_h2"]),
                    tuple(r["c2h4_c2h6"])))
    return out


def fault_code_to_bpa() -> Dict[Optional[str], Any]:
    """JSON 的键只能是字符串，"null" 还原成 Python 的 None 键。"""
    raw = load()["iec60599"]["fault_code_to_bpa"]
    return {(None if k == "null" else k): v for k, v in raw.items()}


def recall_gate() -> Dict[str, Any]:
    return load()["recall_gate"]


def ds_evidence() -> Dict[str, Any]:
    return load().get("ds_evidence", {})


def history() -> Dict[str, Any]:
    return load().get("history", {})
