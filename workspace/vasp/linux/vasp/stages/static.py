#!/usr/bin/env python3
"""Static SCF stage — preparation for DOS (and other post-processing).

Run flow:
  1. Pull CONTCAR + POTCAR + runvasp.pbs (+ vdw_kernel.bindat) from the
     latest 01_opt run on the project.
  2. Stage POSCAR + POTCAR on the remote in a scratch dir and run
     `vaspkit 101 ST` → INCAR, `vaspkit 102 <kspacing>` → KPOINTS.
     The vaspkit-generated files are downloaded back into the local
     input dir.
  3. Render the 01_opt runvasp.pbs with the new PBS -N name
     (`<project>-static-NNN` by default).
  4. Write run.json manifest.

Outputs:
  workspaces/<project>/02_static/run-NNN/input/{POSCAR,POTCAR,INCAR,
  KPOINTS,runvasp.pbs[,vdw_kernel.bindat]}
  workspaces/<project>/02_static/run-NNN/run.json
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"

from core import project as project_module  # noqa: E402
from core import run as run_module  # noqa: E402

STAGE = "static"

DEFAULT_KSPACING = 0.025  # 保留兼容旧调用;实际不再使用,见 KPOINTS_TEMPLATE
PBS_NAME_TEMPLATE_DEFAULT = "{project}-static-{run}"

KPOINTS_TEMPLATE = (
    Path(__file__).resolve().parent.parent / "templates" / "static" / "KPOINTS"
)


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
    template = project.get("pbs_name_template_static") or PBS_NAME_TEMPLATE_DEFAULT
    return template.format(
        project=project.get("project_id", "vasp"),
        run=run_id,
    )


def remote_scratch_dir() -> str:
    """Return a per-process scratch dir on the remote side."""
    return f"/tmp/vaspkit_static_{os.getpid()}_{int(time.time())}"


def stage_poscar_potcar_on_remote(input_dir: Path, remote_dir: str) -> tuple[int, str]:
    """Upload POSCAR+POTCAR as a tar.gz to remote_dir and unpack."""
    tar_path = Path(tempfile.mkstemp(suffix=".tar.gz")[1])
    try:
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(str(input_dir / "POSCAR"), arcname="POSCAR")
            tar.add(str(input_dir / "POTCAR"), arcname="POTCAR")
        upload = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "upload",
             str(tar_path), "--remote", remote_dir + ".tar.gz"],
            capture_output=True, text=True, timeout=300,
        )
        if upload.returncode != 0:
            return upload.returncode, (upload.stderr or upload.stdout or "upload failed")
    finally:
        try:
            tar_path.unlink()
        except OSError:
            pass
    return 0, ""


def generate_incar_via_vaspkit(input_dir: Path) -> tuple[bool, str]:
    """Run vaspkit 101 ST on remote to produce INCAR.

    vaspkit 1.3.5 reads ALL of stdin at startup, then exits after one menu
    operation. So we only generate INCAR here (KPOINTS comes from a fixed
    5×5×1 template per the user's request).

    Returns (success, error_message).
    """
    scratch = remote_scratch_dir()
    rc, err = stage_poscar_potcar_on_remote(input_dir, scratch)
    if rc != 0:
        return False, f"上传 POSCAR/POTCAR 到远端临时目录失败: {err}"

    run_cmd = (
        f"mkdir -p {shlex.quote(scratch)} && "
        f"cd {shlex.quote(scratch)} && "
        f"tar xzf ../{Path(scratch).name}.tar.gz && "
        f"rm -f ../{Path(scratch).name}.tar.gz && "
        f"printf '101\\nST\\n0\\n' | vaspkit > vaspkit_101.log 2>&1; "
        f"test -s INCAR && echo __VASKIT_OK__ || echo __VASKIT_FAIL__"
    )
    rc, out, err = run_server_exec(run_cmd, timeout=180)
    if "__VASKIT_FAIL__" in out or rc != 0:
        try:
            fetch = subprocess.run(
                [sys.executable, str(SERVER_SYNC), "download",
                 f"{scratch}/vaspkit_101.log",
                 "--local", str(input_dir.parent / ".run/logs/vaspkit_101.log")],
                capture_output=True, text=True, timeout=120,
            )
            if fetch.returncode == 0:
                print(f"  (vaspkit_101.log 已下载到 {input_dir.parent / '.run/logs/vaspkit_101.log'})")
        except subprocess.TimeoutExpired:
            pass
        run_server_exec(f"rm -rf {shlex.quote(scratch)}", timeout=30)
        return False, f"vaspkit 未生成 INCAR (out={out!r}, err={err!r})"

    # Fetch INCAR back
    local = input_dir / "INCAR"
    try:
        fetch = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "download",
             f"{scratch}/INCAR", "--local", str(local)],
            capture_output=True, text=True, timeout=300,
        )
    except subprocess.TimeoutExpired:
        run_server_exec(f"rm -rf {shlex.quote(scratch)}", timeout=30)
        return False, "下载 INCAR 超时"
    if fetch.returncode != 0 or not local.exists():
        run_server_exec(f"rm -rf {shlex.quote(scratch)}", timeout=30)
        return False, f"下载 INCAR 失败: {fetch.stderr or fetch.stdout}"

    run_server_exec(f"rm -rf {shlex.quote(scratch)}", timeout=30)
    return True, ""


def render_pbs(opt_pbs_text: str, pbs_name_value: str) -> str:
    """Replace the placeholder -N with the actual PBS name."""
    return re.sub(
        r"#PBS\s+-N\s+\S+", f"#PBS -N {pbs_name_value}",
        opt_pbs_text, count=1,
    )


def patch_incar_for_static(incar_path: Path) -> None:
    """Force two critical parameters for 02_static (DOS-prep SCF):

      ISMEAR  = -5    tetrahedron + Blöchl correction
                      (vaspkit 默认给的是 0=Gaussian,对金属体系静态自洽不合适)
      LCHARG  = .TRUE.  must write CHGCAR (后续 DOS 的输入)

    Replaces existing ISMEAR/LCHARG lines; appends them if missing.
    Preserves comments on existing lines.
    """
    text = incar_path.read_text()
    lines = text.splitlines()
    out: list[str] = []
    ismeaar_done = lcharg_done = False

    for line in lines:
        stripped = line.split("#", 1)[0].strip()
        if not stripped.startswith(("ISMEAR", "LCHARG")) or "=" not in stripped:
            out.append(line)
            continue
        key = stripped.split("=", 1)[0].strip().upper()
        # keep trailing comment if any
        tail = "  " + line.split("#", 1)[1] if "#" in line else ""
        if key == "ISMEAR":
            out.append(f"ISMEAR = -5{tail}    # tetrahedron + Blöchl (强制)")
            ismeaar_done = True
        elif key == "LCHARG":
            out.append(f"LCHARG = .TRUE.{tail}    # 必须写 CHGCAR(强制)")
            lcharg_done = True

    if not ismeaar_done:
        out.append("")
        out.append("ISMEAR = -5    # tetrahedron + Blöchl (强制)")
    if not lcharg_done:
        out.append("LCHARG = .TRUE.    # 必须写 CHGCAR(强制)")

    incar_path.write_text("\n".join(out) + "\n")


def run_remote_run_path(project: dict, run_id: str) -> str:
    """Server path: <remote_root>/02_static/<run-NNN>."""
    return str(
        Path(project["remote_root"]) / run_module.stage_dir_name(STAGE) / run_id
    )


def prepare(project_id: str, run_id: str | None = None,
            workspaces_root: Path | None = None, opt_run: str | None = None) -> dict:
    """Build the 02_static/run-NNN/input/ directory and write run.json.

    KPOINTS 来自 templates/static/KPOINTS(用户固定的 5×5×1 模板)。
    INCAR 由服务器跑 vaspkit 101 ST 生成,再强制修正 ISMEAR=-5 / LCHARG=.TRUE.。
    """
    if opt_run is not None:
        from core.run import RUN_RE
        if not RUN_RE.fullmatch(opt_run):raise ValueError('来源 run 编号无效')
    project = project_module.load(project_id, workspaces_root)
    project_module.validate(project)
    project_root = project_module.local_project_root(project_id, workspaces_root)

    if run_id is None:
        run_id = run_module.next_run_id(project_root, STAGE)
    elif not run_module.RUN_RE.match(run_id):
        raise ValueError(f"run id 必须形如 run-001,收到: {run_id}")

    run_id, run_dir = run_module.create_run(project_root, STAGE, run_id)
    input_dir = run_module.input_dir(run_dir)
    remote_dir = run_remote_run_path(project, run_id)

    header(f"准备 02_static · {project_id} · {run_id}")
    print(f"  本地: {input_dir}")
    print(f"  远端: {remote_dir}")
    print(f"  KPOINTS: 5×5×1 Gamma (来自 templates/static/KPOINTS)")

    opt_run_dir = (run_module.run_path(project_root,'opt',opt_run) if opt_run else project_module.local_opt_run_dir(project_id, workspaces_root))
    opt_contcar = opt_run_dir / "output" / "CONTCAR"
    opt_potcar = opt_run_dir / "input" / "POTCAR"
    opt_pbs = opt_run_dir / "input" / "runvasp.pbs"
    opt_vdw = opt_run_dir / "input" / "vdw_kernel.bindat"

    for f in (opt_contcar, opt_potcar, opt_pbs):
        if not f.exists():
            fail(f"缺少 {f};先完成 01_opt 并归档")
            sys.exit(1)

    # 1. POSCAR from 01_opt CONTCAR, POTCAR from 01_opt input
    step("复制 POSCAR (来自 01_opt CONTCAR)...")
    shutil.copy2(opt_contcar, input_dir / "POSCAR")
    ok(f"POSCAR ({ (input_dir / 'POSCAR').stat().st_size } bytes)")

    step("复制 POTCAR (来自 01_opt input/POTCAR)...")
    shutil.copy2(opt_potcar, input_dir / "POTCAR")
    ok(f"POTCAR ({ (input_dir / 'POTCAR').stat().st_size } bytes)")

    # 2. KPOINTS: 直接从 templates/static/KPOINTS 复制(用户给的 5×5×1 模板)
    #   不再走 vaspkit 102(那依赖 k-spacing,与用户的硬网格要求不一致)
    step("复制 KPOINTS (来自 templates/static/KPOINTS = 5×5×1)...")
    kpoints_template = (
        Path(__file__).resolve().parent.parent / "templates" / "static" / "KPOINTS"
    )
    if not kpoints_template.exists():
        fail(f"模板缺失: {kpoints_template}")
        sys.exit(1)
    shutil.copy2(kpoints_template, input_dir / "KPOINTS")
    ok(f"KPOINTS ({ (input_dir / 'KPOINTS').stat().st_size } bytes)")

    # 3. INCAR via vaspkit 101 ST on remote
    step("服务器跑 vaspkit 101 ST ...")
    ok_flag, err = generate_incar_via_vaspkit(input_dir)
    if not ok_flag:
        fail(err)
        sys.exit(1)
    ok(f"INCAR ({ (input_dir / 'INCAR').stat().st_size } bytes)")

    # 3.5 修正 INCAR 关键参数:
    #   - ISMEAR=-5: 四面体 + Blöchl 修正(金属体系静态自洽标准选择)
    #   - LCHARG=.TRUE.: 必须写 CHGCAR(后续 DOS 的输入)
    # vaspkit 101 ST 默认给的是 ISMEAR=0(高斯展宽),对静态自洽不合适,
    # 这里强制改写。
    step("修正 INCAR: ISMEAR=-5, 确认 LCHARG=.TRUE.")
    patch_incar_for_static(input_dir / "INCAR")
    from core.incar import enable_collinear_spin
    enable_collinear_spin(input_dir / "INCAR", input_dir / "POSCAR")
    ok("INCAR 修正完毕 (ISPIN=2, MAGMOM, LMAXMIX>=4, LORBIT=11, LCHARG=.TRUE.)")

    # 3. runvasp.pbs from 01_opt (replace -N)
    step("复制 runvasp.pbs (替换 -N)...")
    pbs_name_value = pbs_name(project, run_id)
    new_pbs = render_pbs(opt_pbs.read_text(), pbs_name_value)
    (input_dir / "runvasp.pbs").write_text(new_pbs)
    (input_dir / "runvasp.pbs").chmod(0o755)
    ok(f"runvasp.pbs (-N {pbs_name_value})")

    # 4. vdw_kernel.bindat (optional)
    if opt_vdw.exists():
        shutil.copy2(opt_vdw, input_dir / "vdw_kernel.bindat")
        ok(f"vdw_kernel.bindat ({ (input_dir / 'vdw_kernel.bindat').stat().st_size } bytes)")

    # 5. Write run.json manifest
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

    manifest = {
        "schema_version": 2,
        "project_id": project_id,
        "stage": run_module.stage_dir_name(STAGE),
        "run_id": run_id,
        "status": "prepared",
        "dependencies": [f"01_opt/{opt_run_dir.name}"],
        "job_id": None,
        "remote_directory": None,
        "remote_planned": remote_dir,
        "remote_base": project["remote_base"],
        "system_title": project.get("system_title", project_id),
        "pbs_name": pbs_name_value,
        "kpoints_grid": "5x5x1",
        "kpoints_source": "templates/static/KPOINTS",
        "source_opt_run": opt_run_dir.name,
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
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="02_static 阶段:从 01_opt 准备静态自洽输入(用于 DOS)",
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
