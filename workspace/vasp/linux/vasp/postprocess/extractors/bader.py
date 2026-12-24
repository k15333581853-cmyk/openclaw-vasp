"""Non-interactive Bader extraction and validated atom charge mapping."""
import json
import re
import math
import shlex


def analyze(acf, poscar, zval):
    from ase.io import read
    atoms = read(poscar, format='vasp')
    symbols = atoms.get_chemical_symbols()
    # POTCAR/ZVAL follows POSCAR species blocks, including repeated species.
    lines = poscar.read_text().splitlines()
    species = lines[5].split()
    if not species or any(not symbol.isalpha() for symbol in species):
        raise ValueError('需要含元素名称的 POSCAR')
    counts = list(map(int, lines[6].split()))
    if len(counts) != len(species) or sum(counts) != len(symbols):
        raise ValueError('POSCAR 元素和数量不匹配')
    vals = [float(v) for v in re.findall(r'ZVAL\s*=\s*([0-9.eE+-]+)', zval.read_text())]
    if len(vals) != len(species) or not all(math.isfinite(v) and v > 0 for v in vals):
        raise ValueError('ZVAL 与结构元素数目不匹配')
    rows = []
    for line in acf.read_text().splitlines():
        fields = line.split()
        if fields and fields[0].isdigit():
            if len(fields) < 7:
                raise ValueError('ACF 原子行不完整')
            rows.append((int(fields[0]), float(fields[4])))
    if [i for i, _ in rows] != list(range(1, len(symbols)+1)):
        raise ValueError('ACF 原子编号或数量与结构不匹配')
    atom_zvals = [value for value, count in zip(vals, counts) for _ in range(count)]
    result = []
    for (index, electrons), element, valence in zip(rows, symbols, atom_zvals):
        if not math.isfinite(electrons):
            raise ValueError('ACF 电荷不是有限数值')
        result.append(dict(atom=index, element=element, zval=valence,
            electrons=electrons, electron_gain=electrons-valence))
    return result


def extract(project_id: str, run_id: str, source_run: str, api=None, managed=False, auto_analyze=True) -> dict:
    """一键: 准备 → 跑 bader → 提取 ZVAL → 拉结果。"""
    if api is None:
        from cli import bader as api
    header, step, ok, warn, fail = api.header, api.step, api.ok, api.warn, api.fail
    run_server_exec, download_file = api.run_server_exec, api.download_file
    from core import run
    if not all(run.RUN_RE.fullmatch(v) for v in (run_id, source_run)):
        raise ValueError('无效 Bader 或来源 run')
    project = api.load_project(project_id)
    from core import project as project_module
    project_module.validate(project)
    if project_module.sanitize_project_id(project_id) != project_id:
        raise ValueError("无效项目名")

    remote_root = project.get("remote_root") or (
        f"{project.get('remote_base', '/public/home/YOUR_ACCOUNT/ExampleGroup')}/{project_id}"
    )

    # 选 run-id
    local_run = project_module.local_project_root(project_id)/'03_bader'/run_id
    if local_run.exists() and not (managed and (local_run/'.run/logs/workflow/state.json').is_file() and run.read_manifest(local_run).get('source_chgdiff_run')==source_run):
        raise FileExistsError('Bader run 已存在，拒绝覆盖')
    local_run.mkdir(parents=True, exist_ok=managed)
    for name in ('input', 'output', '.run/logs'):
        (local_run/name).mkdir(parents=True, exist_ok=True)
    run.write_manifest(local_run, dict(project_id=project_id, stage='bader', run_id=run_id,
        source_chgdiff_run=source_run, status='preparing'))
    remote_bader = f"{remote_root}/03_bader/{run_id}"

    header(f"Bader 电荷分析 · {project_id} · {run_id}")

    # 1. 找最新可用 chgdiff run
    chg_run = source_run
    remote_chgdir = remote_root+'/04_chgdiff/combined/'+source_run
    step(f"源 04_chgdiff: {remote_chgdir} (chgdiff run={chg_run})")

    # 2. 服务器建目录, 复制文件
    marker=remote_bader+'/.run/bader-source.txt'
    setup_cmd = (
        f"mkdir -p {shlex.quote(remote_root + '/03_bader')} && "
        f"if test -d {shlex.quote(remote_bader)}; then "
        f'test -f {shlex.quote(marker)} && test "$(cat {shlex.quote(marker)})" = {shlex.quote(remote_chgdir)}; '
        f"else mkdir {shlex.quote(remote_bader)} && mkdir -p {shlex.quote(remote_bader+'/.run')} && "
        f"printf %s {shlex.quote(remote_chgdir)} > {shlex.quote(marker)}; fi && "
        f"mkdir -p {shlex.quote(remote_bader + '/.run/logs')} && "
        f"for f in CHGCAR AECCAR0 AECCAR2 POTCAR POSCAR; do "
        f"  if [ -f {shlex.quote(remote_chgdir)}/$f ]; then "
        f"    test -s {shlex.quote(remote_bader)}/$f || cp {shlex.quote(remote_chgdir)}/$f {shlex.quote(remote_bader)}/; "
        f"    echo \"copied $f\"; "
        f"  fi; "
        f"done"
    )
    rc, out, err = run_server_exec(setup_cmd, timeout=120)
    if rc != 0:
        fail(f"服务器准备失败: {err.strip() or out.strip()}")
        run.update_manifest(local_run, status="failed")
        raise RuntimeError("Bader 远端处理失败")
    for line in out.splitlines():
        if "copied" in line:
            ok(line.strip())

    # 3. 服务器跑 bader(两步骤:先 chgsum.pl 合成原子参考电荷,再 bader -ref)
    step("合成原子参考电荷: chgsum.pl AECCAR0 AECCAR2 ...")
    chgsum_cmd = (
        f"cd {shlex.quote(remote_bader)} && "
        'flock -n .run/bader-execution.lock sh -c ' + shlex.quote(
            'test -s .run/chgsum.done || (chgsum.pl AECCAR0 AECCAR2 > .run/logs/chgsum.log 2>&1 && echo done > .run/chgsum.done)') + ' && echo OK || echo FAIL' 
    )
    rc, out, err = run_server_exec(chgsum_cmd, timeout=300)
    if "FAIL" in out or rc != 0:
        fail(f"chgsum.pl 失败: {err.strip() or out.strip()}")
        run.update_manifest(local_run, status="failed")
        raise RuntimeError("Bader 远端处理失败")
    ok("CHGCAR_sum 已生成")

    step("跑 bader CHGCAR -ref CHGCAR_sum ...")
    bader_cmd = (
        f"cd {shlex.quote(remote_bader)} && "
        'flock -n .run/bader-execution.lock sh -c ' + shlex.quote(
            'test -s .run/bader.done || (bader CHGCAR -ref CHGCAR_sum > .run/logs/bader.log 2>&1 && test -s ACF.dat && echo done > .run/bader.done)') + ' && echo OK || echo FAIL' 
    )
    rc, out, err = run_server_exec(bader_cmd, timeout=600)
    if "FAIL" in out or rc != 0:
        fail(f"bader 失败: {err.strip() or out.strip()}")
        run.update_manifest(local_run, status="failed")
        raise RuntimeError("Bader 远端处理失败")
    ok("bader 完成, 生成 ACF.dat / BCF.dat / AVF.dat")

    # 4. 提取 ZVAL
    step("提取 ZVAL ...")
    zval_cmd = (
        f"cd {shlex.quote(remote_bader)} && "
        f"grep ZVAL POTCAR > ZVAL.txt"
    )
    rc, out, err = run_server_exec(zval_cmd, timeout=30)
    if rc != 0:
        warn(f"ZVAL 提取失败: {err.strip() or out.strip()}")
    else:
        ok("ZVAL.txt 已生成")

    # 5. 本地下载结果
    outp = project_module.local_project_root(project_id) / "03_bader" / run_id / "output"
    outp.mkdir(parents=True, exist_ok=True)
    header("下载结果到本地")
    missing = []
    for name in ("ACF.dat", "BCF.dat", "ZVAL.txt", "AVF.dat", "POSCAR"):
        local = local_run/"input"/name if name == "POSCAR" else outp/name
        if download_file(f"{remote_bader}/{name}", local) and local.is_file() and local.stat().st_size:
            ok(f"{name} ({local.stat().st_size} bytes)")
        else:
            warn(f"{name} 下载失败(可能未生成)")
            if name in ('ACF.dat', 'ZVAL.txt', 'POSCAR'):
                missing.append(name)
    if missing:
        run.update_manifest(local_run, status='incomplete', missing_files=missing)
        raise RuntimeError('Bader 必需结果下载失败：'+', '.join(missing))
    try:
        charges = analyze(outp/'ACF.dat', local_run/'input/POSCAR', outp/'ZVAL.txt')
    except Exception as exc:
        run.update_manifest(local_run, status='analysis_failed', error=str(exc))
        raise
    (outp/'charges.json').write_text(json.dumps(charges, ensure_ascii=False, indent=2)+'\n')

    # 6. 写本地 run.json
    local_run = project_module.local_project_root(project_id) / "03_bader" / run_id
    run_json = {
        "project_id": project_id,
        "stage": "bader",
        "run_id": run_id,
        "source_chgdiff_run": chg_run,
        "remote_directory": remote_bader,
        "remote_chgdir": remote_chgdir,
        "status": "completed" if auto_analyze else "data_ready",
        "charges_file": "output/charges.json",
    }
    (local_run / ".run/logs").mkdir(parents=True,exist_ok=True)
    (local_run / ".run/run.json").write_text(
        json.dumps(run_json, indent=2, ensure_ascii=False)
    )

    # 7. 打印 ZVAL
    zval_local = outp / "ZVAL.txt"
    if zval_local.exists():
        print()
        print(f"  ZVAL.txt 内容 ({zval_local.stat().st_size} bytes):")
        for line in zval_local.read_text().splitlines():
            print(f"    {line}")
    if not auto_analyze:
        return {"ok":True,"run_id":run_id,"charges":charges}
    from postprocess.analysis.bader_analysis import analyze_run
    try:
        grouped = analyze_run(local_run)
    except Exception as exc:
        run.update_manifest(local_run, status='analysis_failed', error=str(exc))
        raise
    return {"ok": True, "run_id": run_id, "charges": charges, "analysis": grouped}

