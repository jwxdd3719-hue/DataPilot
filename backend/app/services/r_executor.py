"""RExecutor（§7.2）：Rscript 子进程受限执行。

流程与 §7.2 完全对应：
1. exec/<id>/ 工作目录：输入 parquet（SQL 交接产物或数据集副本）+ user_script.R + run.log
2. Rscript --vanilla harness.R <exec_dir> <timeout>
3. 超时：psutil 杀整棵进程树（AC-31）
4. 失败：解析 outputs/error.json（harness 写入的 stage/message/line）+ run.log 尾部
5. 输出规模上限：单文件 50MB / outputs 总量 200MB（AC-35）
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import psutil

from app.config import settings
from app.core.errors import EXEC_FAILED, EXEC_TIMEOUT, AppError
from app.db import models

HARNESS_PATH = Path(__file__).resolve().parents[2] / "r" / "harness.R"

MAX_SINGLE_FILE_BYTES = 50 * 1024 * 1024
MAX_OUTPUTS_TOTAL_BYTES = 200 * 1024 * 1024
LOG_TAIL_LINES = 30


def _rscript_executable() -> str:
    """定位 Rscript：优先 PATH，回落常见安装目录（服务进程 PATH 可能无 R，D-031）。"""
    import shutil

    if shutil.which("Rscript"):
        return "Rscript"
    for cand in (
        r"C:\Program Files\R\R-4.5.2\bin\x64\Rscript.exe",
        r"C:\Program Files\R\R-4.4.2\bin\x64\Rscript.exe",
        r"C:\Program Files\R\R-4.3.3\bin\x64\Rscript.exe",
        "/usr/local/bin/Rscript",
        "/usr/bin/Rscript",
    ):
        if Path(cand).exists():
            return cand
    return "Rscript"  # 让 Popen 抛出可读错误


def execute_r(
    code: str, execution: models.Execution, input_spec: dict
) -> tuple[dict, list[str], dict | None]:
    """执行用户 R 代码。

    input_spec: {"logical_name": str, "parquet": Path}（单输入；M4 多输入扩展）
    返回 (result_dict, charts, error_dict|None)。
    """
    workdir = Path(execution.workdir) if execution.workdir and Path(execution.workdir).is_absolute() else None
    from app.core.storage import abspath, storage_root

    exec_dir = abspath(execution.workdir) if execution.workdir else storage_root() / "exec" / execution.id
    exec_dir.mkdir(parents=True, exist_ok=True)
    out_dir = exec_dir / "outputs"
    out_dir.mkdir(exist_ok=True)

    # 清空 outputs（幂等重跑）
    for f in out_dir.iterdir():
        f.unlink()

    # 输入清单（manifest 由 harness 读取注入）
    manifest = {
        "inputs": [
            {"logical_name": input_spec["logical_name"], "parquet": str(input_spec["parquet"])}
        ]
    }
    (exec_dir / "input_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    # 用户代码快照（§5.2 user_script.R）
    script_path = exec_dir / "user_script.R"
    script_path.write_text(code, encoding="utf-8")

    # 执行（stdout/stderr → run.log）
    # LC_ALL=en_US.UTF-8：Windows R 默认按 native locale(GBK) 解析 UTF-8 脚本会产生乱码
    # （D-030），必须显式 UTF-8 locale；仅作用于子进程。
    import os

    env = {**os.environ, "LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"}
    log_path = exec_dir / "run.log"
    with log_path.open("wb") as log_f:
        proc = subprocess.Popen(
            [_rscript_executable(), "--vanilla", str(HARNESS_PATH), str(exec_dir), str(settings.r_timeout_seconds)],
            stdout=log_f,
            stderr=subprocess.STDOUT,
            cwd=str(exec_dir),
            env=env,
        )
        try:
            proc.wait(timeout=settings.r_timeout_seconds)
        except subprocess.TimeoutExpired:  # AC-31：杀整棵进程树
            _kill_tree(proc.pid)
            _append_log(log_path, f"\n[harness] TIMEOUT after {settings.r_timeout_seconds}s — process tree killed\n")
            return {}, [], {
                "stage": "r_exec",
                "message": f"R 执行超过 {settings.r_timeout_seconds}s 上限，已终止进程树",
                "line": None,
                "stderr_tail": _log_tail(log_path),
            }

    # 失败路径：优先 harness 的 error.json；否则读 run.log 兜底
    error_path = out_dir / "error.json"
    if proc.returncode != 0:
        line = None
        message = f"R 进程退出码 {proc.returncode}"
        stage = "r_exec"
        if error_path.exists():
            try:
                err = json.loads(error_path.read_text(encoding="utf-8"))
                stage, message, line = err.get("stage", "r_exec"), err.get("message", message), err.get("line")
            except (json.JSONDecodeError, OSError):
                pass
        return {}, [], {
            "stage": stage,
            "message": message,
            "line": line,
            "stderr_tail": _log_tail(log_path),
        }

    # 成功路径：读 result.json + 契约由 harness 已校验；这里再取图表清单
    result_path = out_dir / "result.json"
    if not result_path.exists():
        return {}, [], {
            "stage": "contract",
            "message": "执行成功但未产出 outputs/result.json",
            "line": None,
            "stderr_tail": _log_tail(log_path),
        }

    # 输出规模上限（AC-35）
    total = sum(f.stat().st_size for f in out_dir.rglob("*") if f.is_file())
    if total > MAX_OUTPUTS_TOTAL_BYTES:
        return {}, [], {
            "stage": "r_exec",
            "message": f"输出总量 {total / 1024 / 1024:.0f}MB 超过 200MB 上限",
            "line": None,
            "stderr_tail": _log_tail(log_path),
        }
    for f in out_dir.rglob("*"):
        if f.is_file() and f.stat().st_size > MAX_SINGLE_FILE_BYTES:
            return {}, [], {
                "stage": "r_exec",
                "message": f"单文件 {f.name} 超过 50MB 上限",
                "line": None,
                "stderr_tail": _log_tail(log_path),
            }

    result = json.loads(result_path.read_text(encoding="utf-8"))
    # R write_json(auto_unbox=TRUE) 会把单元素向量标量化——统一回列表并过滤空名
    raw_charts = result.get("charts")
    charts = [raw_charts] if isinstance(raw_charts, str) else list(raw_charts or [])
    charts = [c for c in charts if isinstance(c, str) and c.strip()]
    result["charts"] = charts
    return result, charts, None


def _kill_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for ch in children:
            ch.kill()
        parent.kill()
        psutil.wait_procs(children + [parent], timeout=5)
    except psutil.NoSuchProcess:
        pass


def _log_tail(log_path: Path, lines: int = LOG_TAIL_LINES) -> str:
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])
    except OSError:
        return ""


def _append_log(log_path: Path, text: str) -> None:
    with log_path.open("a", encoding="utf-8") as f:
        f.write(text)
