"""DOS (05_dos) interactive CLI.

Usage:
    s_vasp_dos <project_id>
    s_vasp_dos <project_id> --auto      # 一键:准备 + 提交
    s_vasp_dos <project_id> --status    # 仅看状态
    s_vasp_dos <project_id> --cancel    # 取消任务

Steps:
    1. prepare  : stages/dos.py  从 02_static 复制 POSCAR/POTCAR/INCAR/runvasp.pbs,
                  强制 INCAR: ICHARG=11 + ISMEAR=-5 + EMIN=-10 + EMAX=10,
                  KPOINTS 用 templates/dos/KPOINTS(10×10×1)
    2. submit   : 上传 input/ → <remote_root>/05_dos/run-NNN/,
                  服务器上从 02_static cp CHGCAR 过来(避免大文件传输),
                  qsub
    3. status   : PBS / DOSCAR / PROCAR 状态
    4. archive  : 服务器跑 vaspkit(11 111/114) → TDOS/PDOS_SUM,下载到本地
    5. cancel   : qdel,问是否删远端/本地

Output:
    workspaces/<project>/05_dos/run-NNN/{input,output,run.json}
    ├── input/:   POSCAR, POTCAR, INCAR, KPOINTS, runvasp.pbs[, vdw_kernel.bindat]
    └── output/:  DOSCAR, PROCAR, OUTCAR(下载后)
"""

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from core.run import manifest_root

SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
STAGE_DOS = TOOLS_ROOT / "stages" / "dos.py"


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


def ask(prompt: str, default: str = "") -> str:
    suffix = f" (默认 {default})" if default else ""
    try:
        reply = input(f"  {prompt}{suffix}: ").strip()
    except EOFError:
        reply = ""
    return reply or default


def run_server_exec(cmd: str, timeout: int = 600,
                    show_progress: bool = False) -> tuple[int, str, str]:
    env = None
    stderr = subprocess.PIPE
    if show_progress:
        env = os.environ.copy()
        env.update({
            "SERVER_SYNC_MAX_RETRIES": "3",
            "SERVER_SYNC_RETRY_DELAY": "1",
            "SERVER_SYNC_PROBE_TIMEOUT": "5",
            "SERVER_SYNC_BANNER_TIMEOUT": "8",
            "SERVER_SYNC_MENU_TIMEOUT": "6",
            "SERVER_SYNC_SHELL_TIMEOUT": "12",
            "SERVER_SYNC_VERBOSE": "1",
        })
        stderr = None
    try:
        result = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "exec", cmd],
            stdout=subprocess.PIPE, stderr=stderr, text=True, timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"连接超时({timeout}s)"
    out = result.stdout or ""
    err = result.stderr or "" if result.stderr is not None else ""
    if out.startswith("$ "):
        out = out.split("\n", 1)[1] if "\n" in out else ""
    return result.returncode, out, err


def download_file(remote_path: str, local_path: Path,
                 timeout: int = 7200) -> bool:
    try:
        result = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "download",
             remote_path, "--local", str(local_path)],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        fail("下载超时(2h);可重新选择下载")
        return False
    if result.returncode != 0:
        fail("下载失败,见上方错误")
        return False
    return True


def load_project(project_id: str) -> dict:
    from core import project as project_module
    return project_module.load(project_id)


def _run_ids(project_id: str) -> list[str]:
    from core import project as project_module
    from core import run as run_module
    base = project_module.local_project_root(project_id) / "05_dos"
    if not base.exists():
        return []
    runs = sorted(
        [p.name for p in base.iterdir()
         if p.is_dir() and run_module.RUN_RE.match(p.name)],
        key=lambda v: int(run_module.RUN_RE.match(v).group(1)),
    )
    return runs


def _latest_run_id(project_id: str) -> str:
    runs = _run_ids(project_id)
    return runs[-1] if runs else "run-001"


def _read_manifest(project_id: str, run_id: str) -> tuple[Path, dict]:
    from core import project as project_module
    run_dir = project_module.local_project_root(project_id) / "05_dos" / run_id
    p = run_dir / ".run/run.json"
    if not p.exists():
        return p, {}
    with p.open() as f:
        return p, json.load(f)


def show_project_status(project_id: str) -> None:
    project = load_project(project_id)
    run_id = _latest_run_id(project_id)
    print()
    print("=" * 60)
    print(f"  项目: {project_id}")
    print("=" * 60)
    print(f"  标题:    {project.get('system_title')}")
    print(f"  元素:    {project['elements']} ({project['element_counts']})")
    print(f"  远端根:  {project['remote_root']}")
    print()

    p, data = _read_manifest(project_id, run_id)
    if not data:
        warn(f"05_dos/{run_id}/ 尚未准备")
        return

    print(f"  05_dos/{run_id}:")
    print(f"    status:        {data.get('status')}")
    print(f"    job_id:        {data.get('job_id')}")
    print(f"    PBS:           {data.get('pbs_name')}")
    print(f"    远端:          {data.get('remote_directory') or data.get('remote_planned')}")
    print(f"    KPOINTS:       {data.get('kpoints_grid')} (来自 {data.get('kpoints_source')})")
    print(f"    源 static:     {data.get('source_static_run')}")
    print(f"    远端 static:   {data.get('remote_static_run')}")
    print(f"    依赖:          {data.get('dependencies')}")


def step_prepare(project_id: str, run_id: str | None = None) -> bool:
    """Run stages/dos.py to build the input directory."""
    args = [sys.executable, str(STAGE_DOS), project_id]
    if run_id is not None:
        args.extend(["--run", run_id])
    result = subprocess.run(args, capture_output=True, text=True)
    if result.stdout:
        print(result.stdout)
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr)
        fail("05_dos 准备失败")
        return False
    return True


def step_submit(project_id: str, run_id: str | None = None) -> bool:
    """Upload input/, copy CHGCAR from 02_static on remote, qsub."""
    from core import project as project_module

    run_id = run_id or _latest_run_id(project_id)
    project = load_project(project_id)
    p, data = _read_manifest(project_id, run_id)
    if not data:
        fail("run.json 不存在,先做步骤 1")
        return False

    remote_dir = data.get("remote_directory") or data.get("remote_planned")
    if not remote_dir:
        fail("run.json 缺远端路径")
        return False

    input_dir = manifest_root(p) / "input"
    if not input_dir.is_dir():
        fail(f"input 目录缺失: {input_dir}")
        return False

    files = ("POSCAR", "POTCAR", "INCAR", "KPOINTS", "runvasp.pbs")
    for name in files:
        if not (input_dir / name).exists():
            fail(f"input/{name} 缺失,先做步骤 1")
            return False

    from core.incar import parse
    if parse(input_dir / "INCAR").get("ISPIN", "1").split()[0] == "2":
        static_run = data.get("remote_static_run") or data.get("source_static_run")
        if not static_run:
            fail("缺少静态自洽依赖，拒绝提交自旋 DOS")
            return False
        static_path = f"{project['remote_root']}/02_static/{static_run}"
        script = (
            "import pathlib,re; "
            f"p=pathlib.Path({static_path!r}); "
            "t=(p/'OUTCAR').read_text(errors='replace'); "
            "spin=re.findall(r'ISPIN[ ]*=[ ]*([0-9]+)',t); "
            "lmax=re.findall(r'LMAXMIX[ ]*=[ ]*([0-9]+)',t); "
            "print('__SPIN_SCF_OK__' if spin and spin[-1]=='2' and lmax and int(lmax[-1])>=4 and "
            "'General timing and accounting' in t[-30000:] and (p/'CHGCAR').is_file() "
            "else '__SPIN_SCF_FAIL__')"
        )
        rc, out, _ = run_server_exec('python3 -c ' + shlex.quote(script), timeout=60)
        if rc or '__SPIN_SCF_OK__' not in out:
            fail("源静态计算未完成或不是 ISPIN=2，不能用于自旋 DOS。请先完成新的自旋静态自洽计算。")
            return False

    print()
    print("=" * 60)
    print(f"  提交 05_dos · {project_id} · {run_id}")
    print("=" * 60)
    print(f"  本地:        {input_dir}")
    print(f"  远端:        {remote_dir}")
    print(f"  PBS:         {data.get('pbs_name')}")
    print(f"  源 static:   {data.get('source_static_run')}")

    from remote.workflow_jobs import submit
    try:
        copies = {}
        source=data['source_static_run']
        copies={'CHGCAR':project['remote_root']+'/02_static/'+source+'/CHGCAR'}
        result=submit(manifest_root(p),remote_dir,copies=copies)
        ok('已提交或恢复任务 '+result['job_id'])
        return True
    except (OSError,ValueError,RuntimeError) as exc:
        fail(str(exc));return False


def step_status(project_id: str) -> None:
    from core import project as project_module
    run_id = _latest_run_id(project_id)
    project = load_project(project_id)
    p, data = _read_manifest(project_id, run_id)
    if not data:
        warn("尚未准备")
        return

    remote_dir = data.get("remote_directory") or data.get("remote_planned")
    pbs_name_value = data.get("pbs_name")

    print()
    print("=" * 60)
    print(f"  远端任务状态 · {project_id} · {run_id}")
    print("=" * 60)

    probe_cmd = (
        f"timeout 10 qstat -u YOUR_ACCOUNT 2>&1; "
        f"printf '__FILES_BEGIN__\\n'; "
        f"printf '__CDD__|%s|' {shlex.quote(run_id)}; "
        f"if [ -s '{remote_dir}/DOSCAR' ]; then printf '1|'; else printf '0|'; fi; "
        f"if [ -s '{remote_dir}/PROCAR' ]; then printf '1|'; else printf '0|'; fi; "
        f"if [ -s '{remote_dir}/OUTCAR' ]; then printf '1|'; else printf '0|'; fi; "
        f"if tail -n 300 '{remote_dir}/OUTCAR' 2>/dev/null | grep -q 'General timing and accounting informations for this job'; "
        f"then printf '1|'; else printf '0|'; fi; "
        f"if tail -n 200 '{remote_dir}/batch.err' '{remote_dir}/vasp.out' 2>/dev/null | "
        f"grep -Eqi 'forrtl:|segmentation fault|MPI_ABORT|error termination'; "
        f"then printf '1|'; else printf '0|'; fi; "
        f"if [ -s '{remote_dir}/OSZICAR' ]; then grep -Ec '^[[:space:]]*(DAV:|RMM:)' "
        f"'{remote_dir}/OSZICAR' 2>/dev/null || true; else printf '0\\n'; fi"
    )
    print("  正在连接服务器...", flush=True)
    rc, out, err = run_server_exec(probe_cmd, timeout=90, show_progress=True)
    if rc != 0:
        fail(f"无法连接: {err.strip() or out.strip()}")
        print(f"  job_id: {data.get('job_id') or '-'}")
        return

    queue_by_id: dict[str, str] = {}
    queue_by_name: dict[str, tuple[str, str]] = {}
    has_doscar = has_procar = has_outcar = finished = failed = False
    scf_steps = 0
    in_files = False
    for line in out.splitlines():
        if line == "__FILES_BEGIN__":
            in_files = True
            continue
        if in_files and line.startswith("__CDD__|"):
            parts = line.split("|")
            if len(parts) == 8:
                has_doscar = parts[2] == "1"
                has_procar = parts[3] == "1"
                has_outcar = parts[4] == "1"
                finished = parts[5] == "1"
                failed = parts[6] == "1"
                scf_steps = int(parts[7] or 0)
            continue
        if not in_files:
            parts = line.split()
            if not parts or not parts[0][0].isdigit():
                continue
            state = next(
                (v for v in reversed(parts) if v in "QREHWSTC"), "?"
            )
            short_job_id = parts[0].split(".", 1)[0]
            queue_by_id[short_job_id] = state
            if len(parts) > 3:
                queue_by_name[parts[3]] = (short_job_id, state)

    state_labels = {
        "Q": "排队中", "R": "运行中", "E": "正在退出",
        "H": "已挂起", "W": "等待中", "S": "已暂停",
        "T": "正在转移", "C": "PBS 已完成",
    }

    job_id = data.get("job_id")
    if job_id:
        state = queue_by_id.get(str(job_id).split(".", 1)[0], "NOT_IN_QUEUE")
    else:
        match = next(
            (v for name, value in queue_by_name.items()
             if pbs_name_value and (name.startswith(pbs_name_value[:15])
                                     or pbs_name_value.startswith(name))),
            None,
        )
        if match:
            job_id, state = match
            with p.open() as f:
                d = json.load(f)
            d["job_id"] = job_id
            with p.open("w") as f:
                json.dump(d, f, indent=2, ensure_ascii=False)
        else:
            state = "-"

    if finished and has_doscar:
        label = "已完成,可下载 TDOS/PDOS_SUM"
        code = "completed"
    elif failed:
        label = "运行失败,请检查 batch.err / vasp.out"
        code = "failed"
    elif not job_id:
        label = "未提交"
        code = "not_submitted"
    elif state in state_labels:
        label = state_labels[state]
        code = {"Q": "queued", "R": "running"}.get(state, "active")
    elif state == "NOT_IN_QUEUE" and (has_outcar or has_doscar):
        label = "已退出队列,但结果不完整,请检查 OUTCAR / vasp.out"
        code = "incomplete"
    elif state == "NOT_IN_QUEUE":
        label = "已退出队列且无结果,可能运行失败"
        code = "failed_or_removed"
    else:
        label = "状态未知"
        code = "unknown"

    print(f"  [{run_id}] {label}")
    print(f"    PBS: {pbs_name_value}  job_id: {job_id or '-'}")
    print(f"    远端: {remote_dir}")
    print(f"    queue_state: {state}")
    print(f"    结果: DOSCAR={'有' if has_doscar else '无'}  "
          f"PROCAR={'有' if has_procar else '无'}  "
          f"OUTCAR={'有' if has_outcar else '无'}  "
          f"正常结束={'有' if finished else '无'}")
    if state == "R" or scf_steps:
        print(f"    实时: OSZICAR 已 {scf_steps} 次电子迭代")

    if code == "completed":
        data["status"] = "completed"
    elif job_id:
        data["status"] = "submitted"
    else:
        data["status"] = "prepared"
    with p.open("w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def step_archive(project_id: str) -> bool:
    from cli.dos_export import export_results
    try:
        return export_results(project_id, sys.modules[__name__])
    except (ValueError, OSError) as exc:
        fail(str(exc))
        return False


def find_real_job_id(job_name: str) -> str | None:
    qstat = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec", "qstat -u YOUR_ACCOUNT 2>&1"],
        capture_output=True, text=True, timeout=30,
    )
    for line in qstat.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("Job ID"):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[0][0].isdigit() and parts[3] == job_name:
            return parts[0]
    return None


def is_safe_remote_run_dir(remote_dir: str) -> bool:
    from core import project as project_module
    from core import run as run_module
    path = PurePosixPath(str(remote_dir))
    base = PurePosixPath(project_module.DEFAULT_REMOTE_BASE)
    if not path.is_absolute() or ".." in path.parts:
        return False
    try:
        rel = path.relative_to(base)
    except ValueError:
        return False
    if len(rel.parts) != 3:
        return False
    _project, stage, run_id = rel.parts
    return (stage == "05_dos"
            and run_module.RUN_RE.match(run_id) is not None)


def cancel_dos(project_id: str) -> bool:
    """取消 05_dos 任务:qdel → 确认 → 问是否删远端 → 问是否删本地。"""
    run_id = _latest_run_id(project_id)
    p, data = _read_manifest(project_id, run_id)
    if not data:
        fail(f"{run_id} 尚未准备")
        return False

    job_id = data.get("job_id")
    job_name = data.get("pbs_name")
    remote_dir = data.get("remote_directory") or data.get("remote_planned")
    run_dir = manifest_root(p)

    header(f"取消 05_dos · {project_id} · {run_id}")
    print(f"  PBS:        {job_name or '?'}")
    print(f"  job_id:     {job_id or '(run.json 无)'}")
    print(f"  远端目录:   {remote_dir}")
    print(f"  本地目录:   {run_dir}")

    if not job_id and not job_name:
        warn("无 job_id 也无 PBS 名,无法定位任务")
        return False

    real_job_id = None
    if job_name:
        real_job_id = find_real_job_id(job_name)
        if real_job_id:
            if real_job_id.split(".", 1)[0] != str(job_id):
                warn(f"run.json job_id={job_id} 与 PBS 实际 {real_job_id} 不一致,使用真实 ID")
        else:
            warn(f"qstat 中找不到 Jobname={job_name} 的任务(可能已结束)")
            if not job_id:
                return False
    if not real_job_id:
        real_job_id = str(job_id)

    print(f"\n  → qdel {real_job_id} ...")
    qdel = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec",
         f"qdel {shlex.quote(real_job_id)} 2>&1"],
        capture_output=True, text=True, timeout=30,
    )
    if qdel.returncode != 0:
        warn(f"qdel 命令失败: {qdel.stderr.strip() or qdel.stdout.strip()}")
        return False

    confirmed = False
    for _ in range(30):
        check = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "exec",
             f"qstat -f {shlex.quote(real_job_id)} 2>&1"],
            capture_output=True, text=True, timeout=30,
        )
        if "job_state =" not in check.stdout:
            ok(f"任务 {real_job_id} 已取消")
            confirmed = True
            break
        time.sleep(2)
    if not confirmed:
        warn(f"任务 {real_job_id} 仍在队列中,稍后再查")
        return False

    try:
        remote_ans = input(
            f"\n  是否删除该 run 的远端目录 {remote_dir}? [y/n] (默认 n): "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        remote_ans = "n"

    if remote_ans in ("y", "yes"):
        if not is_safe_remote_run_dir(remote_dir):
            warn(f"拒绝删除不安全的路径: {remote_dir}")
        else:
            quoted = shlex.quote(remote_dir)
            rm = subprocess.run(
                [sys.executable, str(SERVER_SYNC), "exec",
                 f"rm -rf -- {quoted}"],
                capture_output=True, text=True, timeout=60,
            )
            if rm.returncode != 0:
                warn(f"远端删除失败: {rm.stderr.strip() or rm.stdout.strip()}")
            else:
                ok(f"已删除远端目录: {remote_dir}")
                with p.open() as f:
                    d = json.load(f)
                d["job_id"] = None
                d["status"] = "cancelled"
                d["remote_directory"] = None
                with p.open("w") as f:
                    json.dump(d, f, indent=2, ensure_ascii=False)
    else:
        warn(f"已保留远端目录: {remote_dir}")

    if run_dir.exists():
        try:
            local_ans = input(
                f"\n  是否删除该 run 的本地目录 {run_dir}? [y/n] (默认 n): "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            local_ans = "n"

        if local_ans in ("y", "yes"):
            try:
                shutil.rmtree(run_dir)
                ok(f"已删除本地目录: {run_dir}")
            except OSError as exc:
                warn(f"本地删除失败: {exc}")
        else:
            warn(f"已保留本地目录: {run_dir}")

    return True


def interactive_loop(project_id: str) -> int:
    show_project_status(project_id)
    menu = f"""
  05_dos 操作菜单 (项目: {project_id})

    [1] 准备 input/(从 02_static 复制 + INCAR 改 ICHARG=11/ISMEAR=-5/EMIN=-10/EMAX=10)
    [2] 上传 + 服务器上 cp CHGCAR + qsub
    [3] 查看任务状态(PBS / DOSCAR / PROCAR)
    [4] 选择 VASPKIT 111/113/114/115 输出（支持自旋 UP/DW），下载到本地
    [5] 取消任务(qdel + 询问是否删远端/本地)
    [6] 重新查看项目状态
    [0] 退出
"""
    while True:
        print(menu)
        try:
            choice = ask("选择操作", "0")
            if choice == "1":
                step_prepare(project_id)
            elif choice == "2":
                step_submit(project_id)
            elif choice == "3":
                step_status(project_id)
            elif choice == "4":
                step_archive(project_id)
            elif choice == "5":
                cancel_dos(project_id)
            elif choice == "6":
                show_project_status(project_id)
            elif choice in ("0", "q", "quit", "exit"):
                return 0
            else:
                warn(f"未识别选项: {choice}")
        except KeyboardInterrupt:
            print()
            warn("当前操作已中断;返回主菜单")


def auto_run(project_id: str) -> int:
    """One-shot: prepare + submit + status."""
    show_project_status(project_id)
    if not step_prepare(project_id):
        return 1
    if not step_submit(project_id):
        return 1
    print()
    header("已提交;可用 [3] 查看状态")
    step_status(project_id)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="05_dos 阶段:DOS 态密度(非自洽,ICHARG=11),交互式菜单",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  s_vasp_dos Au              # 进入交互菜单
  s_vasp_dos Au --auto       # 一键:准备 + 提交
  s_vasp_dos Au --status     # 仅查看状态
  s_vasp_dos Au --cancel     # 取消任务

KPOINTS: 直接用 templates/dos/KPOINTS 模板(10×10×1 Gamma)
INCAR 强制参数: ICHARG=11 (读 CHGCAR, 非 SCF), ISMEAR=-5, EMIN=-10, EMAX=10
""",
    )
    ap.add_argument("project_id", help="项目名,对应 workspaces/<name>/")
    ap.add_argument("--auto", action="store_true",
                    help="一键完成准备 + 提交")
    ap.add_argument("--status", action="store_true",
                    help="仅查看当前项目状态")
    ap.add_argument("--cancel", action="store_true",
                    help="取消任务(qdel, 然后问是否删远端/本地)")
    ap.add_argument("--advanced", action="store_true", help="使用原分步菜单")
    args = ap.parse_args()

    from core import project as project_module
    project_root = project_module.local_project_root(args.project_id)
    if not (project_root / "project.json").exists():
        sys.exit(f"找不到项目 '{args.project_id}' ({project_root});请先 s_vasp_go <CIF> --project {args.project_id}")

    try:
        project_module.load(args.project_id)
    except (OSError, ValueError) as exc:
        sys.exit(f"项目 '{args.project_id}' 配置不完整: {exc}")

    if args.status:
        show_project_status(args.project_id)
        return 0
    if args.cancel:
        return 0 if cancel_dos(args.project_id) else 1
    if args.auto:
        from remote.workflow_runner import start
        from cli.workflow_menu import options_for
        start(args.project_id,'dos',options_for('dos'))
        return 0
    if args.advanced:return interactive_loop(args.project_id)
    from cli.workflow_menu import menu
    return menu(args.project_id,'dos',lambda:interactive_loop(args.project_id))


from core.workflow import guarded
for _operation in ['step_submit', 'step_archive', 'cancel_dos']:
    globals()[_operation]=guarded(globals()[_operation],lambda project_id,*a,**k: __import__('core.project',fromlist=['local_project_root']).local_project_root(project_id)/'05_dos'/(k.get('run_id') or (a[0] if a and isinstance(a[0],str) else _latest_run_id(project_id))))


if __name__ == "__main__":
    sys.exit(main())
