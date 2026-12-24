"""Non-interactive difference-density extraction, including legacy layouts."""
import json
import shlex
from pathlib import PurePosixPath
from core import run


def resolve_sources(project_id, run_id, project, metadata):
    if not run.RUN_RE.fullmatch(run_id):
        raise ValueError('无效差分 run')
    base = project.get('remote_root') or project['remote_base'].rstrip('/')+'/'+project_id
    combined = metadata.get('remote_directory') or base+'/04_chgdiff/combined/'+run_id
    result = {}
    components = metadata.get('components', {})
    legacy = metadata.get('layout', {}).get('components', {})
    for name in ('combined', 'substrate', 'adsorbate'):
        info = components.get(name, {})
        path = info.get('remote_directory') or info.get('remote_target_dir')
        source_run = info.get('run_id')
        if path:
            result[name] = path
        elif name == 'combined':
            result[name] = combined
        elif source_run:
            if not run.RUN_RE.fullmatch(source_run):
                raise ValueError('无效来源 run')
            result[name] = base+'/04_chgdiff/'+name+'/'+source_run
        elif name in legacy and PurePosixPath(legacy[name]).parent.name == run_id:
            result[name] = combined+'/'+name
        else:
            raise ValueError('缺少明确来源记录：'+name)
        candidate = PurePosixPath(result[name])
        if not candidate.is_absolute() or '..' in candidate.parts or not candidate.is_relative_to(PurePosixPath(base)/'04_chgdiff'):
            raise ValueError('差分来源超出项目阶段目录')
    return result


def extract(project_id: str, run_id: str, api=None) -> bool:
    """Run VASPKIT 314 remotely, verify CHGDIFF.vasp, then download it."""
    if api is None:
        from cli import chgdiff as api
    header, ok, fail = api.header, api.ok, api.fail
    run_server_exec, download_file = api.run_server_exec, api.download_file
    load_project = api.load_project
    header("后处理: CHGDIFF = combined - substrate - adsorbate")
    header("(远程 vaspkit 314)")

    from core import project as project_module

    project = load_project(project_id)
    from core import run
    manifest_path, metadata = api._run_manifest(project_id, run_id)
    if not metadata:
        raise FileNotFoundError("缺少指定差分 run 的元数据")
    sources = resolve_sources(project_id, run_id, project, metadata)

    folder = run.manifest_root(manifest_path)
    existing = run.output_dir(folder)/'CHGDIFF.vasp'
    if existing.exists():
        record = run.log_dir(folder)/'chgdiff-extract.json'
        if (not existing.is_file() or not existing.stat().st_size or not record.is_file()
                or json.loads(record.read_text()).get('source_runs') != sources):
            raise FileExistsError('已有差分数据缺少匹配来源记录，拒绝覆盖或猜测来源')
        return _render(folder, api)

    combined_chgcar = sources['combined'] + '/CHGCAR'
    substrate_chgcar = sources['substrate'] + '/CHGCAR'
    adsorbate_chgcar = sources['adsorbate'] + '/CHGCAR'

    print("  远端三个 CHGCAR 路径:")
    for label, p in (
        ("combined", combined_chgcar),
        ("substrate", substrate_chgcar),
        ("adsorbate", adsorbate_chgcar),
    ):
        print(f"    {label}: {p}")

    check_cmd = (
        f"test -s {shlex.quote(combined_chgcar)} && "
        f"test -s {shlex.quote(substrate_chgcar)} && "
        f"test -s {shlex.quote(adsorbate_chgcar)} && echo OK || echo MISSING"
    )
    rc, out, _ = run_server_exec(check_cmd, timeout=120)
    if rc != 0 or "OK" not in out:
        fail("远端 CHGCAR 缺失,需要先等 PBS 任务完成")
        return False
    ok("远端三个 CHGCAR 都存在")

    run_dir = sources["combined"]
    output_chgdiff = f"{run_dir}/CHGDIFF.vasp"
    existing_cmd = (
        f"if test -s {shlex.quote(output_chgdiff)}; then "
        f"stat -c '__CHGDIFF_OK__|%s' {shlex.quote(output_chgdiff)}; "
        "else echo __CHGDIFF_MISSING__; fi"
    )
    rc, existing_out, _ = run_server_exec(existing_cmd, timeout=60)
    generated = "__CHGDIFF_OK__|" in existing_out

    if generated:
        ok(f"远端 {run_id}/CHGDIFF.vasp 已存在，跳过重复生成")
        generate_out = existing_out
    else:
        print("  正在远端自动运行 VASPKIT 314...")
        vaspkit_input = (
            'printf %s ' + shlex.quote('31\n314\n' + ' '.join((combined_chgcar, substrate_chgcar, adsorbate_chgcar)) + '\n0\n') + ' | vaspkit'
        )
        logdir = run_dir+'/.run/logs'
        log_path = logdir+'/vaspkit-chgdiff.log' 
        generate_cmd = (
            f"cd {shlex.quote(run_dir)} && mkdir -p {shlex.quote(logdir)} && "
            f"timeout 180 script -q -c {shlex.quote(vaspkit_input)} "
            f"{shlex.quote(log_path)} >/dev/null 2>&1; "
            "if test -s CHGDIFF.vasp; then "
            "stat -c '__CHGDIFF_OK__|%s' CHGDIFF.vasp; "
            "else echo __CHGDIFF_MISSING__; "
            f"tail -n 40 {shlex.quote(log_path)} 2>/dev/null; fi"
        )
        _, generate_out, generate_err = run_server_exec(
            generate_cmd, timeout=240, show_progress=True
        )
        generated = "__CHGDIFF_OK__|" in generate_out
        if not generated:
            fail("VASPKIT 未生成 CHGDIFF.vasp，已取消下载")
            if generate_out.strip():
                print("  VASPKIT 日志末尾:")
                for line in generate_out.splitlines():
                    if "__CHGDIFF_MISSING__" not in line:
                        print(f"    {line}")
            if generate_err.strip():
                print(f"    {generate_err.strip()}")
            return False

    size_text = generate_out.split("__CHGDIFF_OK__|", 1)[1].splitlines()[0]
    ok(f"远端 CHGDIFF.vasp 已生成 ({size_text} bytes)")

    output_root = run.output_dir(run.manifest_root(manifest_path))
    output_root.mkdir(parents=True, exist_ok=True)
    local_chgdiff = output_root / "CHGDIFF.vasp"
    if local_chgdiff.exists():
        raise FileExistsError('已有差分结果，拒绝覆盖：'+str(local_chgdiff))

    print()
    print(f"  下载: {output_chgdiff}")
    print(f"  -> {local_chgdiff}")

    if not download_file(output_chgdiff, local_chgdiff):
        return False

    if local_chgdiff.is_file() and local_chgdiff.stat().st_size:
        ok(f"已下载 CHGDIFF.vasp ({local_chgdiff.stat().st_size} bytes)")
    else:
        fail("下载完成但本地文件不存在")
        return False

    logs = run.log_dir(run.manifest_root(manifest_path))
    logs.mkdir(parents=True, exist_ok=True)
    (logs/'chgdiff-extract.json').write_text(json.dumps({'source_runs': sources,
        'output': str(local_chgdiff), 'created_at': run.now()}, indent=2)+'\n')
    return _render(folder, api)



def _render(folder, api):
    from postprocess.service import plot_run
    logs = run.log_dir(folder)
    status = logs/'chgdiff-plot-status.json'
    try:
        result = plot_run(folder, 'chgdiff')
        if result['status'] != 'completed':
            raise RuntimeError(result.get('error', '差分出图失败'))
    except Exception as exc:
        status.write_text(json.dumps({'status':'failed', 'error':str(exc),
            'data_preserved':True, 'updated_at':run.now()}, ensure_ascii=False, indent=2)+'\n')
        api.fail('差分数据已保留，出图失败，可单独重绘：'+str(exc))
        return False
    status.write_text(json.dumps({'status':'completed', 'result':result,
        'updated_at':run.now()}, ensure_ascii=False, indent=2)+'\n')
    return True
