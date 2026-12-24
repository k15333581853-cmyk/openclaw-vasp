"""Calculation run lifecycle and manifest handling.

一次计算 = 一个 run-NNN 目录,内部显示 input/ output/；管理文件隐藏在 .run/ 下。
.run/run.json 记录阶段、job id、远端路径和文件来源。

目录规则见 VASP目录存放规则.txt:
  - 每次计算使用独立的 run-xxx,修改参数或重算必须新建 run,不覆盖旧结果
  - 本地和服务器的 project / stage / run 名称必须一致
"""

import json
import re
from datetime import datetime, timezone
from hashlib import sha256 as _sha256
from pathlib import Path, PurePosixPath
from typing import Any

# 阶段短名 → 目录名。短名用于命令行,目录名用于磁盘。
STAGE_DIRS = {
    "opt": "01_opt",
    "static": "02_static",
    "bader": "03_bader",
    "chgdiff": "04_chgdiff",
    "dos": "05_dos",
    "band": "06_band",
    "elf": "07_elf",
    "cohp": "08_cohp",
    "custom": "90_custom",
}

RUN_SUBDIRS = ("input", "output", ".run/logs")
RUN_RE = re.compile(r"^run-(\d+)$")
MANIFEST_NAME = ".run/run.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    h = _sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def stage_dir_name(stage: str) -> str:
    """接受短名(opt)或目录名(01_opt),统一返回目录名。"""
    if stage in STAGE_DIRS:
        return STAGE_DIRS[stage]
    if stage in STAGE_DIRS.values():
        return stage
    raise ValueError(f"未知阶段: {stage};可用: {sorted(STAGE_DIRS)}")


def stage_path(project_root: Path, stage: str) -> Path:
    return Path(project_root) / stage_dir_name(stage)


def list_runs(project_root: Path, stage: str) -> list[str]:
    """返回该阶段已有的 run id,按编号升序。"""
    base = stage_path(project_root, stage)
    if not base.is_dir():
        return []
    runs = [p.name for p in base.iterdir() if p.is_dir() and RUN_RE.match(p.name)]
    return sorted(runs, key=lambda r: int(RUN_RE.match(r).group(1)))


def next_run_id(project_root: Path, stage: str) -> str:
    runs = list_runs(project_root, stage)
    n = int(RUN_RE.match(runs[-1]).group(1)) + 1 if runs else 1
    return f"run-{n:03d}"


def run_path(project_root: Path, stage: str, run_id: str) -> Path:
    return stage_path(project_root, stage) / run_id


def create_run(project_root: Path, stage: str, run_id: str | None = None,
               exist_ok: bool = False) -> tuple[str, Path]:
    """建立一个 run 目录(含 input/output/.run/logs),返回 (run_id, run_dir)。

    run_id 为 None 时自动取下一个编号。默认拒绝复用已存在的 run,
    因为规则要求重算必须新建 run,不覆盖旧结果。
    """
    run_id = run_id or next_run_id(project_root, stage)
    if not RUN_RE.match(run_id):
        raise ValueError(f"run id 必须形如 run-001,收到: {run_id}")

    run_dir = run_path(project_root, stage, run_id)
    if run_dir.exists() and not exist_ok:
        raise FileExistsError(
            f"{run_dir} 已存在;重算请新建 run(不传 --run 即自动取下一个编号)"
        )
    run_dir.mkdir(parents=True, exist_ok=exist_ok)
    for sub in RUN_SUBDIRS:
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    return run_id, run_dir


def input_dir(run_dir: Path) -> Path:
    return Path(run_dir) / "input"


def output_dir(run_dir: Path) -> Path:
    return Path(run_dir) / "output"


def log_dir(run_dir: Path) -> Path:
    return Path(run_dir) / ".run/logs"


def remote_run_path(remote_root: str, stage: str, run_id: str) -> str:
    """服务器上的 run 目录:<remote_root>/<阶段目录>/<run-NNN>。

    本地 workspaces/<project>/01_opt/run-001
      ↔ 远端 /public/home/YOUR_ACCOUNT/<project>/01_opt/run-001
    """
    return str(PurePosixPath(remote_root) / stage_dir_name(stage) / run_id)


def manifest_path(run_dir: Path) -> Path:
    return Path(run_dir) / MANIFEST_NAME


def read_manifest(run_dir: Path) -> dict[str, Any]:
    p = manifest_path(run_dir)
    if not p.exists():
        raise FileNotFoundError(f"找不到 {p}")
    return json.loads(p.read_text())


def write_manifest(run_dir: Path, data: dict[str, Any]) -> Path:
    p = manifest_path(run_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    from core.workflow import atomic_json, lock
    with lock(run_dir, "manifest", blocking=True):
        atomic_json(p, data)
    return p


def update_manifest(run_dir: Path, **fields: Any) -> dict[str, Any]:
    """局部更新 run.json;timestamps 用嵌套合并,不整块覆盖。"""
    from core.workflow import lock
    with lock(run_dir, "manifest", blocking=True):
        data = read_manifest(run_dir)
        stamps = fields.pop("timestamps", None)
        data.update(fields)
        if stamps:
            data.setdefault("timestamps", {}).update(stamps)
        write_manifest(run_dir, data)
        return data



def manifest_root(path: Path) -> Path:
    """Return run root for both hidden and legacy manifest locations."""
    path=Path(path)
    return path.parent.parent if path.parent.name=='.run' else path.parent
