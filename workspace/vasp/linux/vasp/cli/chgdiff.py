"""Interactive CLI for charge-density difference (CDD) preparation and submission.

Menu-driven flow mirrors `cli/vasp_go.py`. Each numbered choice performs
one atomic step; option 0 exits. The interactive menu is the default;
`--auto` runs the full prepare + validate flow non-interactively.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from core.run import manifest_root

SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
STAGE_CHGDIFF = TOOLS_ROOT / "stages" / "chgdiff.py"
REMOTE_VASP_NEW = TOOLS_ROOT / "remote" / "vasp_new.py"
REMOTE_VASP_STATUS = TOOLS_ROOT / "remote" / "vasp_status.py"
REMOTE_VASP_TAIL = TOOLS_ROOT / "remote" / "vasp_tail.py"

CHGDIFF_COMPONENTS = ("combined", "substrate", "adsorbate")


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
    """Run a single shell command via server_sync.py exec; return (rc, stdout, stderr)."""
    env = None
    stderr = subprocess.PIPE
    if show_progress:
        import os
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
        return 124, "", f"连接服务器超时（{timeout} 秒）"
    out = result.stdout or ""
    err = result.stderr or "" if result.stderr is not None else ""
    if out.startswith("$ "):
        out = out.split("\n", 1)[1] if "\n" in out else ""
    return result.returncode, out, err


def download_file(remote_path: str, local_path: Path) -> bool:
    """Download with live progress; Ctrl+C is handled by the menu loop."""
    try:
        result = subprocess.run(
            [
                sys.executable, str(SERVER_SYNC), "download",
                remote_path, "--local", str(local_path),
            ],
            timeout=7200,
        )
    except subprocess.TimeoutExpired:
        fail("下载超过 2 小时，已停止；可以重新选择下载")
        return False
    if result.returncode != 0:
        fail("下载失败，请检查上方错误信息")
        return False
    return True


def load_project(project_id: str) -> dict:
    from core import project as project_module
    return project_module.load(project_id)


def _run_ids(project_id: str) -> list[str]:
    """Return existing chgdiff run IDs in numeric order."""
    from core import project as project_module

    combined_root = (
        project_module.local_project_root(project_id) / "04_chgdiff" / "combined"
    )
    runs = []
    if combined_root.exists():
        for path in combined_root.glob("run-*"):
            suffix = path.name.removeprefix("run-")
            if path.is_dir() and suffix.isdigit():
                runs.append(path.name)
    return sorted(runs, key=lambda value: int(value.split("-", 1)[1]))


def _latest_run_id(project_id: str) -> str:
    runs = _run_ids(project_id)
    return runs[-1] if runs else "run-001"


def _next_run_id(project_id: str) -> str:
    latest = _latest_run_id(project_id)
    return f"run-{int(latest.split('-', 1)[1]) + 1:03d}"


def _run_manifest(project_id: str, run_id: str | None = None) -> tuple[Path, dict]:
    """Return the unified chgdiff run.json path and its contents."""
    from core import project as project_module

    run_id = run_id or _latest_run_id(project_id)
    combined_dir = project_module.local_chgdiff_run_dir(
        project_id, "combined", run_id
    )
    run_json = combined_dir / ".run/run.json"
    if not run_json.exists():
        return run_json, {}
    with run_json.open() as f:
        return run_json, json.load(f)


def _prepared_components(project_id: str, run_id: str | None = None) -> tuple[str, ...]:
    """Use the prepared manifest as the source of truth for runnable systems."""
    _, data = _run_manifest(project_id, run_id)
    components = data.get("components", {})
    if components:
        return tuple(components)
    return CHGDIFF_COMPONENTS


def show_project_status(project_id: str) -> None:
    """Print summary of 01_opt and three chgdiff runs."""
    from core import project as project_module
    project = load_project(project_id)
    opt_dir = project_module.local_opt_run_dir(project_id)
    opt_out = opt_dir / "output"
    opt_run = opt_dir / ".run/run.json"
    _ensure_opt_outputs(project_id)
    header(f"项目: {project_id}")
    print(f"  标题:    {project.get('system_title')}")
    print(f"  元素:    {project['elements']} ({project['element_counts']})")
    print(f"  substrate={project['substrate_elements']}  adsorbate={project['adsorbate_elements']}")
    print(f"  ENCUT={project['encut']}  KPOINTS={project['kpoints']}")
    print(f"  NGXF/Y/Z = {project['shared_ngxf']}/{project['shared_ngyf']}/{project['shared_ngzf']}")
    print()
    print(f"  本地 {opt_dir.relative_to(project_module.local_project_root(project_id))}/output/: ")
    for name in ("CONTCAR", "OUTCAR"):
        p = opt_out / name
        if p.exists():
            ok(f"{name} ({p.stat().st_size} bytes)")
        else:
            fail(f"{name} 缺失")
    print(f"  本地 {opt_dir.relative_to(project_module.local_project_root(project_id))}/input/: ")
    for name in ("POTCAR",):
        p = opt_dir / "input" / name
        if p.exists():
            ok(f"{name} ({p.stat().st_size} bytes)")
        else:
            fail(f"{name} 缺失")
    print()
    if opt_run.exists():
        with opt_run.open() as f:
            data = json.load(f)
        print(f"  01_opt run.json:")
        print(f"    status: {data.get('status')}")
        print(f"    job_id: {data.get('job_id')}")
        print(f"    remote: {data.get('remote_directory')}")
    print()
    run_id = _latest_run_id(project_id)
    print(f"  差分电荷(combined/{run_id}/ 下):")
    combined_dir = project_module.local_chgdiff_run_dir(
        project_id, "combined", run_id
    )
    run_json = combined_dir / ".run/run.json"
    if not run_json.exists():
        warn(f"尚未准备 ({combined_dir})")
    else:
        with run_json.open() as f:
            d = json.load(f)
        components = d.get("components", {})
        job_ids = d.get("job_ids", {})
        for comp in CHGDIFF_COMPONENTS:
            info = components.get(comp, {})
            pbs = info.get("pbs_name", "?")
            job = job_ids.get(comp, "-")
            status = d.get("status", "?")
            if comp == "combined":
                target = combined_dir
            else:
                target = combined_dir / comp
            ok(f"{comp}: {pbs} job_id={job} -> {target}")


def step_prepare(project_id: str, run_id: str | None = None) -> bool:
    """Run stages/chgdiff.py to build the three component inputs."""
    if run_id is None:
        from remote.workflow_runner import next_id
        run_id=next_id(project_id,'chgdiff')

    if not _ensure_opt_outputs(project_id):
        return False

    header(f"步骤 1/4: 准备 chgdiff 三个分量 ({run_id})")
    result = subprocess.run(
        [sys.executable, str(STAGE_CHGDIFF), project_id, run_id],
        capture_output=True, text=True,
    )
    if result.stdout:
        print(result.stdout)
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr)
        fail("chgdiff 准备失败")
        return False
    ok(f"chgdiff 三个分量准备完成: {run_id}")
    return True


def _ensure_opt_outputs(project_id: str) -> bool:
    """确保 01_opt/<latest-run>/output/ 已有 CONTCAR/OUTCAR/POTCAR。

    差分准备阶段会从这里读 CONTCAR/OUTCAR/POTCAR。
    如果本地缺失而远端存在，自动从远端下载回来。
    """
    from core import project as project_module
    opt_dir = project_module.local_opt_run_dir(project_id)
    opt_output = opt_dir / "output"
    opt_input = opt_dir / "input"
    required = {
        "CONTCAR": opt_output / "CONTCAR",
        "OUTCAR": opt_output / "OUTCAR",
        "POTCAR": opt_input / "POTCAR",
    }
    missing = [p for p in required.values() if not p.exists()]
    if not missing:
        return True
    project = project_module.load(project_id)
    remote_root = project.get("remote_root") or (
        f"{project.get('remote_base', '/public/home/YOUR_ACCOUNT/ExampleGroup')}/{project_id}"
    )
    # 找远端最新的 01_opt/run-xxx
    opt_remote_root = f"{remote_root}/01_opt"
    list_runs = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec",
         f"ls -d {shlex.quote(opt_remote_root)}/run-* 2>/dev/null | xargs -n1 basename | sort || true"],
        capture_output=True, text=True, timeout=30,
    )
    remote_runs = [
        r for r in list_runs.stdout.split()
        if r.startswith("run-")
    ]
    remote_run_id = "run-001"
    if remote_runs:
        remote_run_id = sorted(
            remote_runs, key=lambda v: int(v.split("-", 1)[1])
        )[-1]
    remote_dir = f"{opt_remote_root}/{remote_run_id}"
    print(f"  本地 01_opt 结果不完整,尝试从远端 {remote_dir} 拉取...")

    # 先检查远端目录是否存在,避免逐个文件报错
    check_dir = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec",
         f"test -d {shlex.quote(remote_dir)} && echo __CDD_OK__ || echo __CDD_MISSING__"],
        capture_output=True, text=True, timeout=30,
    )
    # server_sync exec 模式会在第一行加 "$ <cmd>" 前缀,过滤掉
    out_lines = [
        line for line in check_dir.stdout.splitlines()
        if not line.startswith("$ ")
    ]
    out = "\n".join(out_lines).strip()
    if out != "__CDD_OK__":
        fail(f"远端 01_opt 目录不存在: {remote_dir}")
        print("  请确认:")
        print("    1. 01_opt 是否在该项目下已提交过")
        print("    2. 是否需要先跑 s_vasp_go <CIF> --project <项目名> 做结构优化")
        return False

    opt_output.mkdir(parents=True, exist_ok=True)
    opt_input.mkdir(parents=True, exist_ok=True)
    for name, local in required.items():
        if local.exists():
            continue
        remote = f"{remote_dir}/{name}"
        if not download_file(remote, local):
            fail(f"无法从远端拉取 {name},请手动下载")
            return False
        ok(f"  {name} ({local.stat().st_size} bytes)")
    return True


def _component_target_path(project_id: str, component: str,
                             workspaces_root: Path | None = None,
                             run_id: str | None = None) -> Path:
    """Local target path for a chgdiff component under the unified layout."""
    from core import project as project_module
    run_id = run_id or _latest_run_id(project_id)
    combined_dir = project_module.local_chgdiff_run_dir(
        project_id, "combined", run_id, workspaces_root
    )
    canonical=project_module.local_chgdiff_run_dir(project_id,component,run_id,workspaces_root)/'input'
    if canonical.is_dir():return canonical
    if component == "combined":return combined_dir
    return combined_dir / component


def expected_grid(project_id, run_id):
    """Resolve the grid from this run's pinned OPT, never mutable project defaults."""
    from core import project, run
    from stages.chgdiff import _read_ngxf_from_outcar
    folder=project.local_chgdiff_run_dir(project_id,'combined',run_id)
    manifest=run.read_manifest(folder)
    sources=[d for d in manifest.get('dependencies',[]) if __import__('re').fullmatch(r'01_opt/run-\d+',d)]
    if len(sources)!=1:
        raise ValueError('差分 run 缺少唯一明确的优化来源，不能核对 FFT 网格')
    outcar=project.local_project_root(project_id)/sources[0]/'output/OUTCAR'
    grid=_read_ngxf_from_outcar(outcar)
    recorded=manifest.get('fft_grid_source')
    if recorded and recorded['sha256']!=run.sha256(outcar):
        raise ValueError('优化来源 OUTCAR 已变更，不能核对 FFT 网格')
    if any(v<=0 for v in grid):raise ValueError('优化来源 FFT 网格无效')
    return grid


def step_validate(project_id: str, run_id: str | None = None) -> bool:
    """Cross-check the three components for consistency."""
    run_id = run_id or _latest_run_id(project_id)
    header(f"步骤 2/4: 一致性校验 ({run_id})")
    from core import project as project_module
    from core import structure as structure_module
    from core import potcar as potcar_module
    from core import incar as incar_module

    project = load_project(project_id)
    poscars = {}
    for comp in CHGDIFF_COMPONENTS:
        p = _component_target_path(project_id, comp, run_id=run_id) / "POSCAR"
        if not p.exists():
            fail(f"{comp} POSCAR 不存在: {p}")
            return False
        poscars[comp] = structure_module.load(p)

    if not structure_module.verify_lattice_identical(*poscars.values()):
        fail("三个 POSCAR 晶胞不一致")
        return False
    ok("三个 POSCAR 晶胞完全一致")

    expected_counts = {
        "combined":  sum(project["element_counts"].values()),
        "substrate": sum(
            project["element_counts"][s] for s in project["substrate_elements"]
        ),
        "adsorbate": sum(
            project["element_counts"][s] for s in project["adsorbate_elements"]
        ),
    }
    for comp, total in expected_counts.items():
        actual = sum(poscars[comp].counts)
        if actual != total:
            fail(f"{comp} 原子数 {actual} != 期望 {total}")
            return False
        ok(f"{comp}: {actual} 原子 ({poscars[comp].elements})")

    potcars = {}
    for comp in CHGDIFF_COMPONENTS:
        p = _component_target_path(project_id, comp, run_id=run_id) / "POTCAR"
        potcars[comp] = potcar_module.segment_species(p)

    expected_species = {
        "combined":  set(project["elements"]),
        "substrate": set(project["substrate_elements"]),
        "adsorbate": set(project["adsorbate_elements"]),
    }
    for comp in CHGDIFF_COMPONENTS:
        # POTCAR 段顺序必须与该分支实际 POSCAR 的元素顺序逐位一致:
        # VASP 按 POSCAR 物种顺序依次分配 POTCAR 段,顺序错配会让原子拿到
        # 别的元素的赝势。元素集合则要符合 project.json 的三体系划分。
        poscar_species = list(poscars[comp].elements)
        if set(poscar_species) != expected_species[comp]:
            fail(f"{comp} POSCAR 元素 {poscar_species} 与期望 "
                 f"{sorted(expected_species[comp])} 不一致")
            return False
        if potcars[comp] != poscar_species:
            fail(f"{comp} POTCAR 顺序 {potcars[comp]} 与 POSCAR 元素顺序 "
                 f"{poscar_species} 不一致")
            return False
        ok(f"{comp} POTCAR 物种: {potcars[comp]}")

    incars = {}
    for comp in CHGDIFF_COMPONENTS:
        p = _component_target_path(project_id, comp, run_id=run_id) / "INCAR"
        incars[comp] = incar_module.parse(p)
    ref = incars["combined"]
    for comp in ("substrate", "adsorbate"):
        diffs = incar_module.diff(ref, incars[comp])
        if diffs:
            for d in diffs:
                print(f"  {comp}: {d}")
            fail(f"{comp} INCAR 与 combined 不一致")
            return False
    ok("三个 INCAR 字段完全一致")

    try:
        grid=expected_grid(project_id,run_id)
    except (ValueError,OSError) as exc:
        fail(str(exc));return False
    expected_ngxf = {
        "NGXF": str(grid[0]),
        "NGYF": str(grid[1]),
        "NGZF": str(grid[2]),
        "ENCUT": str(project["encut"]),
    }
    for key, want in expected_ngxf.items():
        for comp in CHGDIFF_COMPONENTS:
            if incars[comp].get(key) != want:
                fail(f"{comp} INCAR {key}={incars[comp].get(key)} != 期望 {want}")
                return False
    ok(f"NGXF/Y/Z 与本 run 的优化来源一致: {grid[0]}/{grid[1]}/{grid[2]}；ENCUT={project['encut']}")

    return True


def step_submit_component(project_id: str, component: str,
                          run_id: str | None = None) -> bool:
    """Submit a managed component through the shared fenced entry point."""
    header(f"提交 {component}")
    from core import project as project_module

    run_id = run_id or _latest_run_id(project_id)
    project = load_project(project_id)
    combined_dir = project_module.local_chgdiff_run_dir(
        project_id, "combined", run_id
    )
    run_json = combined_dir / ".run/run.json"
    if not run_json.exists():
        fail("run.json 不存在,先执行步骤 1")
        return False

    canonical=project_module.local_chgdiff_run_dir(project_id,component,run_id)
    if (canonical/'input').is_dir():
        from remote.workflow_jobs import submit
        result=submit(canonical,project_module.remote_run_path(project,component,run_id))
        data=json.loads(run_json.read_text());data.setdefault('job_ids',{})[component]=result['job_id']
        from core.run import write_manifest
        write_manifest(combined_dir,data)
        return True
    raise ValueError('旧差分目录布局不再直接 qsub；请先核对并使用带 input 和 run 元数据的公共提交入口')


def step_submit_all(project_id: str) -> bool:
    run_id = _latest_run_id(project_id)
    _, data = _run_manifest(project_id, run_id)
    if not data:
        fail('没有已准备的当前 run，请先准备；不自动切换历史 run')
        return False
    if not step_validate(project_id,run_id):return False
    for component in tuple(data.get('components',{})) or CHGDIFF_COMPONENTS:
        if not step_submit_component(project_id,component,run_id):return False
    return True


def step_status(project_id: str) -> None:
    """Show submission, queue and completion status for every prepared system."""
    run_id = _latest_run_id(project_id)
    header(f"远端任务状态 ({run_id})")
    project = load_project(project_id)

    run_json, data = _run_manifest(project_id, run_id)
    if not data:
        warn("尚未准备任务，请先执行 [1]")
        return

    if (manifest_root(run_json)/'input').is_dir():
        from postprocess.extractors.chgdiff import resolve_sources
        from remote.workflow_jobs import inspect
        for component,remote in resolve_sources(project_id,run_id,project,data).items():
            print(component,inspect(remote,'chgdiff'))
        return
    components = tuple(data.get("components", {})) or CHGDIFF_COMPONENTS
    job_ids = dict(data.get("job_ids", {}) or {})
    remote_run = data.get("remote_directory") or (
        f"{project['remote_root']}/04_chgdiff/combined/{run_id}"
    )

    specs = []
    for comp in components:
        remote_dir = remote_run if comp == "combined" else f"{remote_run}/{comp}"
        specs.append(shlex.quote(f"{comp}|{remote_dir}"))
    probe_cmd = (
        "timeout 10 qstat -u YOUR_ACCOUNT 2>&1; printf '__FILES_BEGIN__\\n'; "
        f"for spec in {' '.join(specs)}; do "
        "comp=${spec%%|*}; dir=${spec#*|}; printf '__CDD__|%s|' \"$comp\"; "
        "if [ -s \"$dir/CHGCAR\" ]; then printf '1|'; else printf '0|'; fi; "
        "if [ -s \"$dir/OUTCAR\" ]; then printf '1|'; else printf '0|'; fi; "
        "if tail -n 300 \"$dir/OUTCAR\" 2>/dev/null | grep -q 'General timing and accounting informations for this job'; "
        "then printf '1|'; else printf '0|'; fi; "
        "if tail -n 200 \"$dir/batch.err\" \"$dir/vasp.out\" 2>/dev/null | "
        "grep -Eqi 'forrtl:|segmentation fault|MPI_ABORT|error termination'; "
        "then printf '1|'; else printf '0|'; fi; "
        "if [ -s \"$dir/OSZICAR\" ]; then grep -Ec '^[[:space:]]*(DAV:|RMM:)' "
        "\"$dir/OSZICAR\" 2>/dev/null || true; else printf '0\\n'; fi; done"
    )

    print("  正在连接服务器并读取 PBS/OUTCAR/OSZICAR，请稍候...", flush=True)
    rc, out, err = run_server_exec(
        probe_cmd, timeout=90, show_progress=True
    )
    if rc != 0:
        fail(f"无法连接服务器，暂时不能确认运行状态: {err.strip() or '远端查询失败'}")
        for comp in components:
            job_id = job_ids.get(comp)
            state = f"已提交，job_id={job_id}，远端状态未知" if job_id else "未提交"
            print(f"  {comp:<10} {state}")
        return

    queue_by_id: dict[str, str] = {}
    queue_by_name: dict[str, tuple[str, str]] = {}
    remote_files: dict[str, tuple[bool, bool, bool, int, bool]] = {}
    in_files = False
    for line in out.splitlines():
        if line == "__FILES_BEGIN__":
            in_files = True
            continue
        if in_files and line.startswith("__CDD__|"):
            parts = line.split("|")
            if len(parts) == 7:
                remote_files[parts[1]] = (
                    parts[2] == "1", parts[3] == "1", parts[4] == "1",
                    int(parts[6] or 0), parts[5] == "1"
                )
            continue
        if not in_files:
            parts = line.split()
            if not parts or not parts[0][0].isdigit():
                continue
            state = next(
                (value for value in reversed(parts) if value in "QREHWSTC"), "?"
            )
            short_job_id = parts[0].split(".", 1)[0]
            queue_by_id[short_job_id] = state
            if len(parts) > 3:
                queue_by_name[parts[3]] = (short_job_id, state)

    state_labels = {
        "Q": "排队中",
        "R": "运行中",
        "E": "正在退出",
        "H": "已挂起",
        "W": "等待中",
        "S": "已暂停",
        "T": "正在转移",
        "C": "PBS 已完成",
    }
    all_complete = True
    component_statuses = data.setdefault("component_statuses", {})
    for comp in components:
        job_id = job_ids.get(comp)
        pbs_name = data.get("components", {}).get(comp, {}).get("pbs_name", "?")
        has_chgcar, has_outcar, finished, scf_steps, failed = remote_files.get(
            comp, (False, False, False, 0, False)
        )
        if job_id:
            state = queue_by_id.get(str(job_id).split(".", 1)[0], "NOT_IN_QUEUE")
        else:
            match = next(
                (value for name, value in queue_by_name.items()
                 if name.startswith(pbs_name[:15]) or pbs_name.startswith(name)),
                None,
            )
            if match:
                job_id, state = match
                job_ids[comp] = job_id
            else:
                state = "-"

        if finished and has_chgcar:
            label = "已完成，可下载"
            code = "completed"
        elif failed:
            label = "运行失败，请检查 batch.err/vasp.out"
            code = "failed"
        elif not job_id:
            label = "未提交"
            code = "not_submitted"
        elif state in state_labels:
            label = state_labels[state]
            code = {"Q": "queued", "R": "running"}.get(state, "active")
        elif state == "NOT_IN_QUEUE" and (has_outcar or has_chgcar):
            label = "已退出队列，但结果不完整，请检查 OUTCAR/vasp.out"
            code = "incomplete"
        elif state == "NOT_IN_QUEUE":
            label = "已退出队列且无结果，可能运行失败"
            code = "failed_or_removed"
        else:
            label = "状态未知"
            code = "unknown"

        all_complete = all_complete and code == "completed"
        component_statuses[comp] = code
        print(f"  [{comp}] {label}")
        print(f"    PBS: {pbs_name}  job_id: {job_id or '-'}  queue_state: {state}")
        print(f"    结果: OUTCAR={'有' if has_outcar else '无'}  "
              f"CHGCAR={'有' if has_chgcar else '无'}  "
              f"正常结束标志={'有' if finished else '无'}")
        if state == "R" or scf_steps:
            print(f"    实时进度: OSZICAR 中已记录 {scf_steps} 次电子迭代")

    if all_complete:
        data["status"] = "completed"
        ok("全部任务已正常结束，可以进行下载或 CHGDIFF 后处理")
    else:
        data["status"] = "submitted" if job_ids else "prepared"
        warn("仍有任务未完成，暂不建议进入下载/后处理")
    data["job_ids"] = job_ids
    with run_json.open("w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def step_archive(project_id: str, component: str) -> bool:
    """Download result files from remote and update run.json."""
    run_id = _latest_run_id(project_id)
    header(f"下载 {component} 结果 ({run_id})")
    project = load_project(project_id)
    run_json, data = _run_manifest(project_id, run_id)
    if not data:
        fail(f"{run_id} run.json 不存在")
        return False
    components = tuple(data.get("components", {})) or CHGDIFF_COMPONENTS
    if component not in components:
        fail(f"{component} 不在 {run_id} 中")
        return False
    from core import project as project_module
    canonical=project_module.local_chgdiff_run_dir(project_id,component,run_id)
    if (canonical/'input').is_dir():
        from remote.workflow_jobs import collect
        collect(canonical,project_module.remote_run_path(project,component,run_id),['OUTCAR','CHGCAR','AECCAR0','AECCAR2'])
        return True
    job_id = data.get("job_ids", {}).get(component)
    if not job_id:
        fail(f"{component} 没有 job_id,先提交")
        return False
    remote_run = data.get("remote_directory") or (
        f"{project['remote_root']}/04_chgdiff/combined/{run_id}"
    )
    remote_dir = remote_run if component == "combined" else f"{remote_run}/{component}"

    combined_dir = manifest_root(run_json)
    output_dir = combined_dir if component == "combined" else combined_dir / component
    output_dir.mkdir(parents=True, exist_ok=True)
    files = ["CHGCAR", "AECCAR0", "AECCAR2", "OUTCAR", "vasp.out", "OSZICAR"]
    for name in files:
        rc, out, err = run_server_exec(
            f"ls {remote_dir}/{name} >/dev/null 2>&1 && echo present || echo missing"
        )
        if "present" in out:
            local = output_dir / name
            print(f"  下载 {name} ...")
            if not download_file(f"{remote_dir}/{name}", local):
                continue
            ok(f"  {name} ({local.stat().st_size} bytes)")

    data.setdefault("downloads", {})[component] = True
    with run_json.open("w") as f:
        json.dump(data, f, indent=2)
    ok(f"{component} 已归档")
    return True


def step_chgdiff_merge(project_id: str, run_id: str | None = None) -> bool:
    from postprocess.extractors.chgdiff import extract
    return extract(project_id, run_id or _latest_run_id(project_id))


def interactive_loop(project_id: str) -> int:
    show_project_status(project_id)
    menu = f"""
  差分电荷操作菜单 (项目: {project_id})

    [1] 准备 chgdiff 三个分量(运行 stages/chgdiff.py)
    [2] 一致性校验(原子数/POTCAR 段/INCAR)
    [3] 提交全部任务(自动适配体系数量)
    [7] 查看任务状态(未提交/排队/运行/完成/异常)
    [8] 下载 combined 结果
    [9] 下载 substrate 结果
    [10] 下载 adsorbate 结果
    [11] 提取差分数据并自动调用 VESTA 绘制黄青等值面图
    [12] 重新查看项目状态
    [0] 退出
"""
    while True:
        print(menu)
        try:
            choice = ask("选择操作", "0")
            if choice == "1":
                step_prepare(project_id)
            elif choice == "2":
                step_validate(project_id)
            elif choice == "3":
                step_submit_all(project_id)
            elif choice == "7":
                step_status(project_id)
            elif choice == "8":
                step_archive(project_id, "combined")
            elif choice == "9":
                step_archive(project_id, "substrate")
            elif choice == "10":
                step_archive(project_id, "adsorbate")
            elif choice == "11":
                step_chgdiff_merge(project_id)
            elif choice == "12":
                show_project_status(project_id)
            elif choice in ("0", "n", "no", "q", "quit", "exit"):
                _cleanup_prompt(project_id)
                return 0
            else:
                warn(f"未识别选项: {choice}")
        except KeyboardInterrupt:
            print()
            warn("当前操作已中断，已返回主菜单；可选择 [7] 查看任务状态")


def auto_run(project_id: str) -> int:
    """One-shot prepare + validate + submit-all + status."""
    show_project_status(project_id)
    if not step_prepare(project_id):
        return 1
    if not step_validate(project_id):
        return 1
    if not step_submit_all(project_id):
        return 1
    print()
    header("所有任务已提交,可使用 [7] 查看状态")
    step_status(project_id)
    return 0


def _cleanup_prompt(project_id: str) -> None:
    from core import project as project_module
    current=_latest_run_id(project_id)
    folder=project_module.local_chgdiff_run_dir(project_id,'combined',current)
    if (folder/'input').is_dir():
        from remote.workflow_control import cancel_job
        if ask('取消当前三体系任务并保留所有文件？y/n','n').lower()=='y':
            for component in CHGDIFF_COMPONENTS:
                print(cancel_job(project_module.local_chgdiff_run_dir(project_id,component,current)))
        return
    """退出 [0] 前询问是否清理 chgdiff 本地 run 目录。

    适用条件:04_chgdiff 目录存在(任何 run 准备过、提交过、完成后都算)。
    提供 3 选项:
      y: 删除 latest run 的 combined/、substrate/、adsorbate/、output/
      a: 删除整个 04_chgdiff 目录(所有 run)
      n / Enter: 保留
    """
    import shutil
    from core import project as project_module

    chgdiff_root = (
        project_module.local_project_root(project_id) / "04_chgdiff"
    )
    if not chgdiff_root.exists():
        return

    run_ids = _run_ids(project_id)
    run_status_lines = []
    for rid in run_ids:
        _, d = _run_manifest(project_id, rid)
        if d:
            run_status_lines.append(
                f"    {rid}: {d.get('status', '?')}"
            )

    latest = run_ids[-1] if run_ids else None
    candidates = []
    if latest:
        combined_root = project_module.local_chgdiff_run_dir(
            project_id, "combined", latest
        )
        if combined_root.exists():
            candidates.append(combined_root)
    output_dir = chgdiff_root / "output"
    if output_dir.exists():
        candidates.append(output_dir)

    if not candidates:
        # 04_chgdiff 存在但所有子目录都空,直接问要不要清
        pass

    print()
    print("  退出 chgdiff 前清理选项:")
    print(f"    {chgdiff_root}")
    if run_status_lines:
        print("    run 状态:")
        for line in run_status_lines:
            print(line)
    for p in candidates:
        print(f"    - {p}")
    try:
        answer = input(
            "  是否清理本次 chgdiff 的本地目录? [y/a(全部)/n] (默认 n): "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer not in ("y", "yes", "a", "all"):
        print("  已保留本地 chgdiff 目录")
        return
    if answer in ("a", "all"):
        targets = [chgdiff_root]
    else:
        targets = list(candidates) if candidates else [chgdiff_root]
    for path in targets:
        try:
            shutil.rmtree(path)
            print(f"  ✓ 已删除: {path}")
        except OSError as exc:
            print(f"  ⚠ 删除失败 {path}: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="差分电荷(CDD)交互式流程",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  s_vasp_chgdiff Au-graphdiyne          # 进入交互菜单
  s_vasp_chgdiff Au-graphdiyne --auto   # 一键准备+提交
  s_vasp_chgdiff Au-graphdiyne --status # 仅查看状态
        """,
    )
    ap.add_argument("project_id", help="项目名,对应 workspaces/<name>/")
    ap.add_argument("--auto", action="store_true",
                    help="一键完成准备+校验+提交,不进入交互菜单")
    ap.add_argument("--status", action="store_true",
                    help="仅查看当前项目状态")
    ap.add_argument("--advanced", action="store_true", help="使用原分步菜单")
    args = ap.parse_args()

    from core import project as project_module
    project_root = project_module.local_project_root(args.project_id)
    if not (project_root / "project.json").exists():
        sys.exit(
            f"找不到项目 '{args.project_id}'({project_root})。"
            f"请先运行:s_vasp_go <CIF> --project {args.project_id}"
        )

    try:
        project_module.load(args.project_id)
    except (OSError, ValueError) as exc:
        sys.exit(f"项目 '{args.project_id}' 配置不完整: {exc}")
    from core import project as project_check
    try:
        project_check.validate(project_check.load(args.project_id))
    except ValueError as exc:
        sys.exit(
            f"项目 '{args.project_id}' 缺少 chgdiff 必需的字段:{exc}\n"
            f"请补齐后重试,或者使用其它项目。"
        )

    if args.status:
        show_project_status(args.project_id)
        return 0
    if args.auto:
        from remote.workflow_runner import start
        from cli.workflow_menu import options_for
        start(args.project_id,'chgdiff',options_for('chgdiff'))
        return 0
    if args.advanced:return interactive_loop(args.project_id)
    from cli.workflow_menu import menu
    return menu(args.project_id,'chgdiff',lambda:interactive_loop(args.project_id))


from core.workflow import guarded
for _operation in ['step_submit_component', 'step_submit_all', 'step_archive', 'step_chgdiff_merge', '_cleanup_prompt', 'step_validate']:
    globals()[_operation]=guarded(globals()[_operation],lambda project_id,*a,**k: __import__('core.project',fromlist=['local_project_root']).local_project_root(project_id)/'04_chgdiff/combined'/_latest_run_id(project_id))


if __name__ == "__main__":
    sys.exit(main())
