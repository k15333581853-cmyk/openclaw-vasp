#!/usr/bin/env python3
"""DOS (Density of States) calculation stage.

Reads CHGCAR from a finished 02_static run, then runs VASP in
non-self-consistent mode (ICHARG=11) on a denser K-mesh to compute
total DOS (DOSCAR) and projected DOS (PROCAR).

Run flow:
  1. Pull POSCAR + POTCAR + INCAR + runvasp.pbs (+ vdw_kernel.bindat)
     from the latest 02_static run.
  2. Patch INCAR to force:
        ICHARG  = 11     non-self-consistent, read CHGCAR
        ISMEAR  = -5     tetrahedron + Blöchl
        EMIN    = -10    DOS 能量范围下限
        EMAX    =  10    DOS 能量范围上限
  3. KPOINTS from templates/dos/KPOINTS (10×10×1 Gamma, fixed).
  4. Write run.json manifest. CHGCAR is NOT downloaded here — it gets
     copied on remote by the submit step (avoids ~100 MB transfer).

Output:
  workspaces/<project>/05_dos/run-NNN/input/{POSCAR,POTCAR,INCAR,
  KPOINTS,runvasp.pbs[,vdw_kernel.bindat]}
  workspaces/<project>/05_dos/run-NNN/run.json
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"

from core import project as project_module  # noqa: E402
from core import run as run_module  # noqa: E402

STAGE = "dos"
PBS_NAME_TEMPLATE_DEFAULT = "{project}-dos-{run}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def header(title: str) -> None:
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)


def step(msg: str) -> None:
    print(f"  · {msg}")


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def warn(msg: str) -> None:
    print(f"  ⚠ {msg}")


def fail(msg: str) -> None:
    print(f"  ✗ {msg}")


def run_server_exec(cmd: str, timeout: int = 120) -> tuple[int, str, str]:
    try:
        result = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "exec", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"超时({timeout}s)"
    out = result.stdout or ""
    if out.startswith("$ "):
        out = out.split("\n", 1)[1] if "\n" in out else ""
    return result.returncode, out, result.stderr or ""


def pbs_name(project: dict, run_id: str) -> str:
    template = project.get("pbs_name_template_dos") or PBS_NAME_TEMPLATE_DEFAULT
    return template.format(
        project=project.get("project_id", "vasp"),
        run=run_id,
    )


def render_pbs(opt_pbs_text: str, pbs_name_value: str) -> str:
    return re.sub(
        r"#PBS\s+-N\s+\S+", f"#PBS -N {pbs_name_value}",
        opt_pbs_text, count=1,
    )


def patch_incar_for_dos(incar_path: Path) -> None:
    """Force critical parameters for 05_dos (non-self-consistent):

      ICHARG  = 11     non-SC, read CHGCAR from disk
      ISMEAR  = -5     tetrahedron + Blöchl (DOS 默认)
      EMIN    = -10    DOS 能量范围下限(eV,VASP 原始能量参考)
      EMAX    =  10    DOS 能量范围上限(eV,VASP 原始能量参考)

    Replaces existing lines; appends them if missing.
    Preserves comments on existing lines.
    """
    from core.incar import set_parameters
    set_parameters(incar_path, {"ICHARG": "11", "ISMEAR": "-5", "EMIN": "-10", "EMAX": "10"})


def find_latest_static_run_remote(project: dict) -> tuple[str, str]:
    """Return (run_id, remote_static_dir) for the latest 02_static run on
    remote that has CHGCAR (the only file we copy from 02_static)."""
    remote_root = project["remote_root"]
    static_dir = f"{remote_root}/02_static"
    rc, out, _ = run_server_exec(
        f"test -d {shlex.quote(static_dir)} && ls -d {shlex.quote(static_dir)}/run-* 2>/dev/null"
        f" | xargs -n1 basename | sort || true",
        timeout=30,
    )
    runs = sorted([r for r in out.split() if r.startswith("run-")],
                  key=lambda v: int(v.split("-", 1)[1]))
    for r in reversed(runs):
        chk = (f"test -s {shlex.quote(static_dir + '/' + r)}/CHGCAR && "
               f"echo OK || echo MISSING")
        rc2, out2, _ = run_server_exec(chk, timeout=30)
        if "OK" in out2:
            return r, f"{static_dir}/{r}"
    return "run-001", f"{static_dir}/run-001"


def find_latest_local_static_run(project_id: str,
                                  workspaces_root: Path | None = None
                                  ) -> tuple[Path, str]:
    """Return (run_dir, run_id) for the latest local 02_static run that
    has input/ files (POSCAR/POTCAR/INCAR/runvasp.pbs) ready to copy."""
    from core import project as project_module
    opt_root = project_module.local_project_root(project_id, workspaces_root) / "02_static"
    if not opt_root.exists():
        return opt_root / "run-001", "run-001"
    runs = sorted(
        [p.name for p in opt_root.iterdir()
         if p.is_dir() and run_module.RUN_RE.match(p.name)],
        key=lambda v: int(run_module.RUN_RE.match(v).group(1)),
    )
    if not runs:
        return opt_root / "run-001", "run-001"
    return opt_root / runs[-1], runs[-1]


def run_remote_run_path(project: dict, run_id: str) -> str:
    return str(
        Path(project["remote_root"]) / run_module.stage_dir_name(STAGE) / run_id
    )


def prepare(project_id: str, run_id: str | None = None,
            workspaces_root: Path | None = None, source_run: str | None = None) -> dict:
    """Build 05_dos/run-NNN/input/ directory and write run.json.

    CHGCAR is NOT copied here — it gets copied on remote by the submit
    step (avoids ~100 MB transfer).
    """
    if source_run is not None:
        from core.run import RUN_RE
        if not RUN_RE.fullmatch(source_run):raise ValueError('来源 run 编号无效')
    project = project_module.load(project_id, workspaces_root)
    project_module.validate(project)
    project_root = project_module.local_project_root(project_id, workspaces_root)

    if run_id is None:
        run_id = run_module.next_run_id(project_root, STAGE)
    elif not run_module.RUN_RE.match(run_id):
        raise ValueError(f"run id 必须形如 run-001,收到: {run_id}")

    # 找最新的本地 02_static run(input/ 文件齐全)
    if source_run:
        static_dir,static_run=run_module.run_path(project_root,'static',source_run),source_run
    else:
        static_dir, static_run = find_latest_local_static_run(project_id, workspaces_root)
    static_input = static_dir / "input"
    static_poscar = static_input / "POSCAR"
    static_potcar = static_input / "POTCAR"
    static_pbs = static_input / "runvasp.pbs"
    static_incar = static_input / "INCAR"
    static_vdw = static_input / "vdw_kernel.bindat"

    for f in (static_poscar, static_potcar, static_pbs, static_incar):
        if not f.exists():
            fail(f"缺少 {f};先完成 02_static 准备")
            sys.exit(1)

    from core.incar import parse, enable_collinear_spin
    if parse(static_incar).get("ISPIN", "1").split()[0] != "2":
        raise ValueError("自旋 DOS 必须读取 ISPIN=2 的静态自洽结果。请先用 s_vasp_static 新建并完成自旋计算，再准备 DOS。")

    run_id, run_dir = run_module.create_run(project_root, STAGE, run_id)
    input_dir = run_module.input_dir(run_dir)
    remote_dir = run_remote_run_path(project, run_id)

    header(f"准备 05_dos · {project_id} · {run_id}")
    print(f"  本地: {input_dir}")
    print(f"  远端: {remote_dir}")
    print(f"  KPOINTS: 10×10×1 Gamma (来自 templates/dos/KPOINTS)")


    # 1. POSCAR ← 02_static
    step("复制 POSCAR (来自 02_static/input)...")
    shutil.copy2(static_poscar, input_dir / "POSCAR")
    ok(f"POSCAR ({ (input_dir / 'POSCAR').stat().st_size } bytes)")

    # 2. POTCAR ← 02_static
    step("复制 POTCAR (来自 02_static/input)...")
    shutil.copy2(static_potcar, input_dir / "POTCAR")
    ok(f"POTCAR ({ (input_dir / 'POTCAR').stat().st_size } bytes)")

    # 3. KPOINTS ← templates/dos/KPOINTS (10×10×1)
    step("复制 KPOINTS (来自 templates/dos/KPOINTS = 10×10×1)...")
    kpoints_template = (
        Path(__file__).resolve().parent.parent / "templates" / "dos" / "KPOINTS"
    )
    if not kpoints_template.exists():
        fail(f"模板缺失: {kpoints_template}")
        sys.exit(1)
    shutil.copy2(kpoints_template, input_dir / "KPOINTS")
    ok(f"KPOINTS ({ (input_dir / 'KPOINTS').stat().st_size } bytes)")

    # 4. INCAR ← 02_static INCAR, then force DOS critical params
    step("复制 INCAR (来自 02_static)...")
    shutil.copy2(static_incar, input_dir / "INCAR")
    ok(f"INCAR ({ (input_dir / 'INCAR').stat().st_size } bytes)")

    step("修正 INCAR: ICHARG=11, ISMEAR=-5, EMIN=-10, EMAX=10")
    patch_incar_for_dos(input_dir / "INCAR")
    enable_collinear_spin(input_dir / "INCAR", input_dir / "POSCAR")
    ok("INCAR 修正完毕 (ICHARG=11, ISMEAR=-5, EMIN=-10, EMAX=10)")

    # 5. runvasp.pbs ← 02_static, replace -N
    step("复制 runvasp.pbs (替换 -N)...")
    pbs_name_value = pbs_name(project, run_id)
    new_pbs = render_pbs(static_pbs.read_text(), pbs_name_value)
    (input_dir / "runvasp.pbs").write_text(new_pbs)
    (input_dir / "runvasp.pbs").chmod(0o755)
    ok(f"runvasp.pbs (-N {pbs_name_value})")

    # 6. vdw_kernel.bindat (optional)
    if static_vdw.exists():
        shutil.copy2(static_vdw, input_dir / "vdw_kernel.bindat")
        ok(f"vdw_kernel.bindat ({ (input_dir / 'vdw_kernel.bindat').stat().st_size } bytes)")

    # 7. Write run.json
    files = {
        name: {"path": f"input/{name}", "sha256": run_module.sha256(input_dir / name)}
        for name in ("POSCAR", "INCAR", "KPOINTS", "POTCAR", "runvasp.pbs")
        if (input_dir / name).exists()
    }
    if (input_dir / "vdw_kernel.bindat").exists():
        files["vdw_kernel.bindat"] = {
            "path": "input/vdw_kernel.bindat",
            "sha256": run_module.sha256(input_dir / "vdw_kernel.bindat"),
        }

    # 8. 解析远端最新的 02_static run(JSON 标注)
    remote_static_run = static_run  # 必须与所复制的结构和 INCAR 来自同一次静态计算

    manifest = {
        "schema_version": 2,
        "project_id": project_id,
        "stage": run_module.stage_dir_name(STAGE),
        "run_id": run_id,
        "status": "prepared",
        "dependencies": [f"02_static/{static_run}"],
        "job_id": None,
        "remote_directory": None,
        "remote_planned": remote_dir,
        "remote_base": project["remote_base"],
        "system_title": project.get("system_title", project_id),
        "pbs_name": pbs_name_value,
        "kpoints_grid": "10x10x1",
        "kpoints_source": "templates/dos/KPOINTS",
        "source_static_run": static_run,
        "remote_static_run": remote_static_run,
        "input_files": files,
        "timestamps": {"prepared_at": _now()},
    }
    run_module.write_manifest(run_dir, manifest)
    ok(f"run.json 已写入")

    print()
    print(f"  ✓ 准备完成: {run_dir}")
    return {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "input_dir": str(input_dir),
        "remote_dir": remote_dir,
        "pbs_name": pbs_name_value,
        "source_static_run": static_run,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="05_dos 阶段:从 02_static 准备 DOS 输入(non-SC,ICHARG=11)",
    )
    ap.add_argument("project_id", help="项目名,对应 workspaces/<name>/")
    ap.add_argument("--run", help="指定 run 编号(默认自动取下一个)")
    ap.add_argument("--workspaces-root", type=Path, default=None,
                    help="覆盖 workspaces 路径(用于测试)")
    args = ap.parse_args(argv)

    summary = prepare(
        args.project_id, run_id=args.run,
        workspaces_root=args.workspaces_root,
    )
    print()
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
