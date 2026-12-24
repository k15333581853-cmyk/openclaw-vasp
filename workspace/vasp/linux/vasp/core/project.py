"""Project metadata loader and validator.

The project.json is the single source of truth for a VASP project.
All chgdiff preparation reads from this file; nothing should be hard-coded.
"""

import json
import re
import shutil
from pathlib import Path
from typing import Any


# core/project.py -> core/ -> vasp/ -> linux/ -> school-server-tools/
REPO_ROOT = Path(__file__).resolve().parents[3]
WORKSPACES_ROOT = REPO_ROOT / "workspaces"
DEFAULT_REMOTE_BASE = "/public/home/YOUR_ACCOUNT/ExampleGroup"


def _workspaces(workspaces_root: Path | None = None) -> Path:
    """workspaces/ 的位置由本文件推导,不写死绝对路径,仓库整体搬家也不会断。"""
    return workspaces_root or WORKSPACES_ROOT


REQUIRED_FIELDS = (
    "project_id",
    "system_title",
    "elements",
    "element_counts",
    "substrate_elements",
    "adsorbate_elements",
    "kpoints",
    "encut",
    "vdw_settings",
    "shared_ngxf",
    "shared_ngyf",
    "shared_ngzf",
    "pbs_name_template_chgdiff",
    "remote_base",
    "remote_root",
)


def load(project_id: str, workspaces_root: Path | None = None) -> dict[str, Any]:
    workspaces = _workspaces(workspaces_root)
    project_path = workspaces / project_id / "project.json"
    if not project_path.exists():
        raise FileNotFoundError(f"找不到项目: {project_path}")
    with project_path.open() as f:
        return json.load(f)


def validate(data: dict[str, Any]) -> None:
    missing = [f for f in REQUIRED_FIELDS if f not in data]
    if missing:
        raise ValueError(f"project.json 缺少必备字段: {missing}")

    elems = data["elements"]
    counts = data["element_counts"]
    if sum(counts.values()) <= 0:
        raise ValueError("element_counts 总和必须大于 0")

    substrate = data["substrate_elements"]
    adsorbate = data["adsorbate_elements"]
    if set(substrate) | set(adsorbate) != set(elems):
        raise ValueError("substrate_elements + adsorbate_elements 必须等于 elements")

    if set(substrate) & set(adsorbate):
        raise ValueError("substrate_elements 与 adsorbate_elements 不应有交集")


def substrate_elements(data: dict[str, Any]) -> list[str]:
    return list(data["substrate_elements"])


def adsorbate_elements(data: dict[str, Any]) -> list[str]:
    return list(data["adsorbate_elements"])


def get_ngxf(data: dict[str, Any]) -> int:
    return int(data["shared_ngxf"])


def get_ngyf(data: dict[str, Any]) -> int:
    return int(data["shared_ngyf"])


def get_ngzf(data: dict[str, Any]) -> int:
    return int(data["shared_ngzf"])


def pbs_name(data: dict[str, Any], component: str) -> str:
    template = data["pbs_name_template_chgdiff"]
    return template.format(component=component)


def pbs_name_static(data: dict[str, Any], run_id: str) -> str:
    """PBS task name for the 02_static (DOS-prep) run.

    Project may override via ``pbs_name_template_static``; default is
    ``<project_id>-static-NNN``.
    """
    template = data.get("pbs_name_template_static") or "{project}-static-{run}"
    return template.format(
        project=data.get("project_id", "vasp"),
        run=run_id,
    )


def remote_run_path(data: dict[str, Any], component: str, run_id: str) -> str:
    return f"{data['remote_root']}/04_chgdiff/{component}/{run_id}"


def local_project_root(project_id: str, workspaces_root: Path | None = None) -> Path:
    return _workspaces(workspaces_root) / project_id


def _latest_opt_run_id(project_id: str, workspaces_root: Path | None = None) -> str:
    """返回 01_opt/ 下编号最大的 run-xxx。"""
    opt_root = local_project_root(project_id, workspaces_root) / "01_opt"
    if not opt_root.exists():
        return "run-001"
    runs = [
        p.name for p in opt_root.iterdir()
        if p.is_dir() and p.name.startswith("run-")
    ]
    if not runs:
        return "run-001"
    return sorted(runs, key=lambda v: int(v.split("-", 1)[1]))[-1]


def local_opt_run_dir(project_id: str, workspaces_root: Path | None = None) -> Path:
    return (
        local_project_root(project_id, workspaces_root)
        / "01_opt"
        / _latest_opt_run_id(project_id, workspaces_root)
    )


def local_opt_output_dir(project_id: str, workspaces_root: Path | None = None) -> Path:
    return local_opt_run_dir(project_id, workspaces_root) / "output"


def local_opt_input_dir(project_id: str, workspaces_root: Path | None = None) -> Path:
    return local_opt_run_dir(project_id, workspaces_root) / "input"


def local_chgdiff_run_dir(project_id: str, component: str, run_id: str,
                          workspaces_root: Path | None = None) -> Path:
    return (local_project_root(project_id, workspaces_root)
            / "04_chgdiff" / component / run_id)


def local_run_dir(project_id: str, stage: str, run_id: str,
                  workspaces_root: Path | None = None) -> Path:
    """通用的 <project>/<阶段目录>/<run-NNN>(chgdiff 因为多一层 component 用上面那个)。"""
    from core import run as run_module
    return run_module.run_path(
        local_project_root(project_id, workspaces_root), stage, run_id
    )


def sanitize_project_id(name: str) -> str:
    """项目名要同时能当本地目录名和远端目录名,去掉特殊字符。"""
    cleaned = re.sub(r"[^\w\-]", "_", name).strip("_")
    if not cleaned:
        raise ValueError(f"无法从 {name!r} 得到合法的项目名")
    return cleaned


def find_existing_project_by_elements(element_counts: dict[str, int] | None,
                                      exclude: str | None = None,
                                      workspaces_root: Path | None = None
                                      ) -> str | None:
    """在 workspaces 中查找 element_counts 相同的已有项目。

    主要用于把 CIF 文件名被误当作项目名时引导到正式项目。
    """
    if not element_counts:
        return None
    workspaces = _workspaces(workspaces_root)
    if not workspaces.exists():
        return None
    for path in sorted(workspaces.iterdir()):
        if not path.is_dir():
            continue
        if exclude and path.name == exclude:
            continue
        proj_file = path / "project.json"
        if not proj_file.exists():
            continue
        try:
            data = json.loads(proj_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        existing_counts = data.get("element_counts")
        if existing_counts and existing_counts == element_counts:
            return path.name
    return None


def cif_element_counts(cif_path: Path) -> dict[str, int] | None:
    """读 CIF，返回按元素名排序的原子计数。读不动就返回 None。"""
    try:
        from ase.io import read
    except ImportError:
        return None
    try:
        atoms = read(str(cif_path))
    except Exception:
        return None
    numbers = atoms.get_atomic_numbers()
    if numbers is None or len(numbers) == 0:
        return None
    from collections import Counter
    return {
        sym: count
        for sym, count in sorted(Counter(atoms.get_chemical_symbols()).items())
    }


def ensure_project(project_id: str, *, source_cif: Path | None = None,
                   remote_base: str = DEFAULT_REMOTE_BASE,
                   workspaces_root: Path | None = None,
                   allow_collide: bool = False) -> tuple[Path, dict[str, Any]]:
    """确保 workspaces/<project_id>/ 骨架和 project.json 存在,返回 (根目录, 数据)。

    已存在的 project.json 不会被覆盖,只在缺字段时补齐路径类字段。
    source_cif 给了就复制进 00_source/(同名已存在则跳过)。

    当 ``source_cif`` 给定时,如果 ``project_id`` 同名 workspace 已经在使用但
    元素清单完全不同(很可能是把 CIF 文件名当成了项目名),默认拒绝覆盖,
    改为返回真正能匹配该结构的项目路径,避免后续 chgdiff/dos 错接到错误项目。
    """
    from core import run as run_module

    existing_root = local_project_root(project_id, workspaces_root)
    cif_counts = cif_element_counts(source_cif) if source_cif else None

    if not allow_collide and cif_counts and (existing_root / "project.json").exists():
        try:
            existing_data = json.loads((existing_root / "project.json").read_text())
        except (OSError, json.JSONDecodeError):
            existing_data = {}
        existing_counts = existing_data.get("element_counts")
        if existing_counts is not None and existing_counts != cif_counts:
            match = find_existing_project_by_elements(
                cif_counts, exclude=project_id, workspaces_root=workspaces_root,
            )
            if match and match != project_id:
                raise FileExistsError(
                    f"项目 '{project_id}' 元素是 {existing_counts},"
                    f"和当前 CIF 的 {cif_counts} 不一致。"
                    f"已经存在元素相同的项目 '{match}',"
                    f"请改用: --project {match}"
                )
            raise FileExistsError(
                f"项目 '{project_id}' 元素是 {existing_counts},"
                f"和当前 CIF 的 {cif_counts} 不一致。"
                f"请指定与 CIF 元素对应的项目名,例如 --project <你的项目名>。"
            )

    root = local_project_root(project_id, workspaces_root)
    (root / "00_source").mkdir(parents=True, exist_ok=True)
    for stage_dir in run_module.STAGE_DIRS.values():
        (root / stage_dir).mkdir(parents=True, exist_ok=True)
    for component in ("01_singlepoint", "02_singlepoint", "03_cohp"):
        (root / "08_cohp" / component).mkdir(parents=True, exist_ok=True)
    (root / "99_archive").mkdir(parents=True, exist_ok=True)

    path = root / "project.json"
    data: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}

    if source_cif is not None:
        dst = root / "00_source" / Path(source_cif).name
        if not dst.exists():
            shutil.copy2(source_cif, dst)
        data.setdefault("source_cif", f"00_source/{dst.name}")

    # 只补齐缺失项,不动用户已经写好的值
    defaults = {
        "schema_version": 2,
        "project_id": project_id,
        "system_title": project_id,
        "local_root": str(root),
        "remote_base": remote_base,
        "remote_root": f"{remote_base.rstrip('/')}/{project_id}",
        "stages": list(run_module.STAGE_DIRS.values()) + ["99_archive"],
        "cohp_components": ["01_singlepoint", "02_singlepoint", "03_cohp"],
    }
    changed = False
    # Extend existing project layouts when the next stage is introduced.
    stages = data.get("stages")
    if isinstance(stages, list):
        for new_stage in ("06_band", "07_elf", "08_cohp"):
            if new_stage not in stages:
                index = next((i for i, stage in enumerate(stages)
                              if stage in ("90_custom", "99_archive")), len(stages))
                stages.insert(index, new_stage)
                changed = True
    for k, v in defaults.items():
        if k not in data:
            data[k] = v
            changed = True

    if cif_counts:
        if "elements" not in data:
            data["elements"] = list(cif_counts)
            changed = True
        if "element_counts" not in data:
            data["element_counts"] = cif_counts
            changed = True
        if "substrate_elements" not in data or "adsorbate_elements" not in data:
            sorted_species = sorted(
                cif_counts.items(), key=lambda item: (-item[1], item[0])
            )
            if len(sorted_species) >= 2:
                substrate, adsorbate = (
                    [sorted_species[0][0]],
                    [sorted_species[-1][0]],
                )
            else:
                substrate, adsorbate = list(cif_counts), []
            if "substrate_elements" not in data:
                data["substrate_elements"] = substrate
                changed = True
            if "adsorbate_elements" not in data:
                data["adsorbate_elements"] = adsorbate
                changed = True
        if "kpoints" not in data:
            data["kpoints"] = {"grid": [3, 3, 1], "type": "Gamma"}
            changed = True
        if "encut" not in data:
            data["encut"] = 480
            changed = True
        if "vdw_settings" not in data:
            data["vdw_settings"] = {"IVDW": 11, "LUSE_VDW": False}
            changed = True
        if "pbs_resources" not in data:
            data["pbs_resources"] = {
                "nodes": 1,
                "ppn": 120,
                "walltime": "default",
                "ncore": 8,
                "kpar": 1,
            }
            changed = True
        if "pbs_name_template_chgdiff" not in data:
            project_prefix = project_id.replace("-", "")
            data["pbs_name_template_chgdiff"] = (
                f"{project_prefix}-chgdiff-{{component}}"
            )
            changed = True
        if "shared_ngxf" not in data or "shared_ngyf" not in data or "shared_ngzf" not in data:
            data["shared_ngxf"] = 0
            data["shared_ngyf"] = 0
            data["shared_ngzf"] = 0
            data["ngxf_ngyf_ngzf_source"] = "outcar"
            changed = True

    if changed or not path.exists():
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return root, data


def remote_root(data: dict[str, Any]) -> str:
    return data["remote_root"]
