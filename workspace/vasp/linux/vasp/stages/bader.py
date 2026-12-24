"""Bader charge analysis stage.

Prepares the Bader analysis input from a finished chgdiff run.
Reads CONTCAR and CHGCAR from `04_chgdiff/combined/run-xxx/` to
generate a runnable Bader task.

The actual Bader analysis (ACF.dat / BCF.dat) is done by `bader` script
on a compute node, not on a local workstation. This stage writes:
  - input/POSCAR  (copied from 04_chgdiff combined CONTCAR)
  - input/CHGCAR   (copied from 04_chgdiff combined CHGCAR)
  - input/INCAR    (LAECHG = .TRUE.)
  - input/KPOINTS  (same as chgdiff)
  - input/POTCAR   (same as chgdiff combined)
  - input/runvasp.pbs
  - run.json

The Bader program reads CHGCAR, computes Bader volumes, writes
ACF.dat and BCF.dat into the run directory.
"""

import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from core import project as project_module


STAGE_NAME = "bader"
REQUIRED_INPUT_NAMES = (
    "POSCAR", "CHGCAR", "POTCAR", "INCAR", "KPOINTS", "runvasp.pbs"
)


def _tools_root() -> Path:
    return TOOLS_ROOT


def _template(name: str) -> Path:
    return _tools_root() / "templates" / "bader" / name


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _format_kpoints(kpoints: dict) -> str:
    grid = kpoints["grid"]
    ktype = kpoints.get("type", "Gamma")
    header = kpoints.get("header", "K-Spacing Value to Generate K-Mesh: 0.040")
    return "\n".join([
        header,
        "0",
        ktype,
        "  " + "    ".join(str(n) for n in grid),
        "0.0  0.0  0.0",
        "",
    ])


def _read_common_pbs() -> str:
    pbs = _tools_root() / "templates" / "common" / "runvasp.pbs"
    if not pbs.exists():
        raise FileNotFoundError(f"PBS 模板缺失: {pbs}")
    return pbs.read_text()


def _render_pbs(common_text: str, pbs_name: str) -> str:
    return re.sub(r"#PBS\s+-N\s+\S+", f"#PBS -N {pbs_name}", common_text, count=1)


def _incar_substitutions(project: dict) -> dict:
    return {
        "system_title": project["system_title"],
        "encut": project["encut"],
        "shared_ngxf": project["shared_ngxf"],
        "shared_ngyf": project["shared_ngyf"],
        "shared_ngzf": project["shared_ngzf"],
        "vdw_IVDW": project["vdw_settings"]["IVDW"],
        "pbs_n_nodes": project["pbs_resources"]["nodes"],
        "pbs_n_ppn": project["pbs_resources"]["ppn"],
        "pbs_ncore": project["pbs_resources"]["ncore"],
        "pbs_kpar": project["pbs_resources"]["kpar"],
    }


def _latest_complete_chgdiff_run_id(project_id: str, workspaces_root: Path | None = None) -> str:
    """返回 04_chgdiff/combined/ 下编号最大且三件套(CONTCAR/CHGCAR/POTCAR)齐全的 run-xxx。"""
    base = project_module.local_project_root(project_id, workspaces_root) / "04_chgdiff" / "combined"
    if not base.exists():
        return "run-001"
    runs = sorted(
        [p for p in base.iterdir() if p.is_dir() and p.name.startswith("run-")],
        key=lambda v: int(v.name.split("-", 1)[1]),
    )
    for r in reversed(runs):
        if (r / "CONTCAR").exists() and (r / "CHGCAR").exists() and (r / "POTCAR").exists():
            return r.name
    return runs[-1].name if runs else "run-001"


def prepare(project_id: str, run_id: str = "run-001",
            workspaces_root: Path | None = None) -> dict:
    """准备 Bader 任务输入。

    从 04_chgdiff/combined/<chgdiff-run>/ 读 CONTCAR/CHGCAR/POTCAR,
    复制到 03_bader/<run-id>/input/, 写 INCAR/KPOINTS/runvasp.pbs。
    """
    project = project_module.load(project_id, workspaces_root)
    project_module.validate(project)

    # 来源 chgdiff run
    chgdiff_run = _latest_complete_chgdiff_run_id(project_id, workspaces_root)
    chgdiff_combined = (
        project_module.local_chgdiff_run_dir(
            project_id, "combined", chgdiff_run, workspaces_root
        )
    )
    src_contcar = chgdiff_combined / "CONTCAR"
    src_chgcar = chgdiff_combined / "CHGCAR"
    src_potcar = chgdiff_combined / "POTCAR"
    # 本地缺失则从远端拉
    project = project_module.load(project_id, workspaces_root)
    remote_root = project.get("remote_root") or (
        f"{project.get('remote_base', '/public/home/YOUR_ACCOUNT/ExampleGroup')}/{project_id}"
    )
    remote_chgdiff = f"{remote_root}/04_chgdiff/combined/{chgdiff_run}"
    for src_name, src_path in (
        ("CONTCAR", src_contcar),
        ("CHGCAR", src_chgcar),
        ("POTCAR", src_potcar),
    ):
        if not src_path.exists():
            print(f"  本地缺少 {src_path},尝试从远端拉取...")
            sys.path.insert(0, str(TOOLS_ROOT.parent.parent))
            from cli.chgdiff import download_file
            if not download_file(f"{remote_chgdiff}/{src_name}", src_path):
                sys.exit(
                    f"  ✗ 缺少 {src_path};"
                    f"先完成 04_chgdiff 计算(菜单 [3]/[7]/[8])"
                )

    # 目标目录
    bader_run_dir = (
        project_module.local_project_root(project_id, workspaces_root)
        / "03_bader" / run_id
    )
    bader_input = bader_run_dir / "input"
    bader_output = bader_run_dir / "output"
    bader_input.mkdir(parents=True, exist_ok=True)
    bader_output.mkdir(parents=True, exist_ok=True)

    # 复制来源文件
    shutil.copy2(src_contcar, bader_input / "CONTCAR")
    shutil.copy2(src_chgcar, bader_input / "CHGCAR")
    shutil.copy2(src_potcar, bader_input / "POTCAR")

    # INCAR (LAECHG = .TRUE. 用于 Bader)
    from core import incar as incar_module
    subs = _incar_substitutions(project)
    incar_text = incar_module.render_file(_template("INCAR"), subs)
    (bader_input / "INCAR").write_text(incar_text)

    # KPOINTS
    (bader_input / "KPOINTS").write_text(_format_kpoints(project["kpoints"]))

    # PBS
    pbs_name = f"{project_id}-bader-{run_id.split('-')[-1]}"
    pbs_text = _render_pbs(_read_common_pbs(), pbs_name)
    pbs_path = bader_input / "runvasp.pbs"
    pbs_path.write_text(pbs_text)
    pbs_path.chmod(0o755)

    # run.json
    inputs = {
        "POSCAR": _sha256(bader_input / "CONTCAR"),
        "CHGCAR": _sha256(bader_input / "CHGCAR"),
        "POTCAR": _sha256(bader_input / "POTCAR"),
        "INCAR": _sha256(bader_input / "INCAR"),
        "KPOINTS": _sha256(bader_input / "KPOINTS"),
        "runvasp.pbs": _sha256(pbs_path),
    }

    run_json = {
        "schema_version": 1,
        "project_id": project_id,
        "stage": STAGE_NAME,
        "run_id": run_id,
        "status": "prepared",
        "dependencies": [f"04_chgdiff/combined/{chgdiff_run}"],
        "job_id": None,
        "remote_directory": (
            f"{project.get('remote_base', '/public/home/YOUR_ACCOUNT/ExampleGroup')}"
            f"/{project_id}/03_bader/{run_id}"
        ),
        "remote_base": project.get("remote_base"),
        "system_title": project["system_title"],
        "source_chgdiff_run": chgdiff_run,
        "pbs_name": pbs_name,
        "input_files": inputs,
        "timestamps": {"prepared_at": _now()},
    }
    (bader_run_dir / ".run/logs").mkdir(parents=True,exist_ok=True)
    (bader_run_dir / ".run/run.json").write_text(
        json.dumps(run_json, indent=2, ensure_ascii=False)
    )

    return {
        "run_dir": str(bader_run_dir),
        "input_dir": str(bader_input),
        "output_dir": str(bader_output),
        "source_chgdiff_run": chgdiff_run,
        "pbs_name": pbs_name,
        "input_files": inputs,
    }


def status_summary(project_id: str, run_id: str = "run-001",
                   workspaces_root: Path | None = None) -> None:
    project = project_module.load(project_id, workspaces_root)
    run_dir = (
        project_module.local_project_root(project_id, workspaces_root)
        / "03_bader" / run_id
    )
    run_json = run_dir / ".run/run.json"
    if not run_json.exists():
        print(f"[bader/{run_id}] 尚未 prepare: {run_dir}")
        return
    data = json.loads(run_json.read_text())
    print(
        f"[bader/{run_id}] status={data.get('status')} "
        f"job_id={data.get('job_id')} pbs={data.get('pbs_name')} "
        f"source_chgdiff={data.get('source_chgdiff_run')}"
    )


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.exit(
            "用法: stages/bader.py <project_id> [run_id] [--workspaces-root PATH]"
        )
    project_id = argv[1]
    run_id = argv[2] if len(argv) > 2 and not argv[2].startswith("--") else "run-001"
    workspaces_root = None
    for i, arg in enumerate(argv):
        if arg == "--workspaces-root" and i + 1 < len(argv):
            workspaces_root = Path(argv[i + 1]).expanduser()
    summary = prepare(project_id, run_id=run_id, workspaces_root=workspaces_root)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
