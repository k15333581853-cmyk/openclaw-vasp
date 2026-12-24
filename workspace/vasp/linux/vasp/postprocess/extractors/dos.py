"""Interactive DOS extraction into matching, readable local/remote folders."""
import json
import re
import shlex
from datetime import datetime
from core.run import manifest_root
from pathlib import Path

TASKS = {'111': '总 DOS', '113': '按元素分开 PDOS',
         '114': '指定原子/元素 PDOS 加和', '115': '指定原子和轨道 PDOS'}
FOLDER_NAMES = {'111': '111-total-DOS', '113': '113-element-PDOS',
                '114': '114-selected-atoms', '115': '115-selected-orbitals'}
ORBITALS = {'s', 'p', 'd', 'f', 'py', 'pz', 'px', 'dxy', 'dyz', 'dz2', 'dxz', 'dx2', 'all'}


def result_folder_name(task, selections):
    selections=normalize_selections(task,selections)
    name = FOLDER_NAMES[task]
    if selections:
        detail = '-'.join(atoms + ('-' + orbitals if orbitals else '')
                          for atoms, orbitals in selections)
        detail = re.sub(r'[^A-Za-z0-9-]+', '-', detail)[:100].strip('-')
        name += '-' + detail
    return name


def reserve_result_folder(base, remote_base, name, run_remote):
    """Reserve the same unused name on both sides, never reuse existing output."""
    for index in range(1, 10000):
        export_id = name if index == 1 else f'{name}-{index}'
        local = base / export_id
        try:
            local.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            continue
        remote = remote_base.rstrip('/') + '/' + export_id
        script = (
            'import pathlib; '
            f'p=pathlib.Path({remote!r}); p.parent.mkdir(parents=True,exist_ok=True); '
            "p.mkdir(); print('__RESERVED__')"
        )
        rc, out, err = run_remote('python3 -c ' + shlex.quote(script), timeout=60)
        if rc == 0 and '__RESERVED__' in out:
            return local, remote
        local.rmdir()  # Only our empty local reservation, never result files.
        if 'FileExistsError' not in out + err:
            raise RuntimeError('无法创建远端结果目录: ' + (err or out))
    raise FileExistsError('同名结果过多')


def validate_atoms(value):
    from ase.data import chemical_symbols
    symbols={s.lower():s for s in chemical_symbols[1:]}
    result=[]
    for token in value.split():
        if token.lower()=='all':result.append('all')
        elif token.lower() in symbols:result.append(symbols[token.lower()])
        elif re.fullmatch(r'\d+(?:-\d+)?',token):result.append(token)
        else:raise ValueError('请输入有效元素符号、原子编号或范围，例如 Pd、C、1-4 73、all')
    if not result:raise ValueError('原子/元素选择不能为空')
    return ' '.join(result)


def normalize_selections(task,selections):
    result=[]
    for atoms,orbitals in selections:
        atoms=validate_atoms(atoms)
        orbitals=' '.join(orbitals.lower().split())
        if str(task)=='115' and (not orbitals or not set(orbitals.split())<=ORBITALS):
            raise ValueError('轨道支持 s p d f py pz px dxy dyz dz2 dxz dx2 all（不区分大小写）')
        result.append((atoms,orbitals))
    return result


def build_input(task, selections=()):
    if task not in TASKS:
        raise ValueError('仅支持 111、113、114、115')
    selections=normalize_selections(task,selections)
    lines = ['11', task]
    if task == '114':
        if len(selections) != 1:
            raise ValueError('114 需要一组原子选择')
        lines += ['1', validate_atoms(selections[0][0])]
    elif task == '115':
        # VASPKIT 1.3.5: atoms -> orbitals, repeated until blank atom input.
        if not selections:
            raise ValueError('115 至少选择一组原子和轨道')
        for atoms, orbitals in selections:
            validate_atoms(atoms)
            if not orbitals.split() or not set(orbitals.split()) <= ORBITALS:
                raise ValueError('轨道支持 s p d f py pz px dxy dyz dz2 dxz dx2 all')
            lines += [atoms, orbitals]
        lines += ['']
    return '\n'.join(lines + ['0', '0', ''])


def collect_requests(ask, show=print):
    show('\n选择输出（可多选，例如 111 113 114 115）：')
    for task, title in TASKS.items():
        show(f'  [{task}] {title}')
    show('  [0] 返回；114/115 可多次提取，原子编号以 DOS 目录 POSCAR 为准')
    raw = ask('输出选项', '111 113').replace(',', ' ').replace('，', ' ')
    if raw.strip() == '0':
        return []
    tasks = list(dict.fromkeys(raw.split()))
    if not tasks or any(t not in TASKS for t in tasks):
        raise ValueError('请选择 111、113、114、115，可空格分隔')
    result = []
    for task in tasks:
        selections = []
        if task == '114':
            selections = [(ask('选择原子/元素（Au、C、1-4 73、all）', 'all'), '')]
        elif task == '115':
            while True:
                atoms = ask('选择原子/元素；输入 0 结束分组', '0')
                if atoms == '0':
                    break
                orbitals = ask('选择轨道（例如 d、p、s pz、all）', 'all')
                selections.append((atoms, orbitals))
            if not selections:
                continue
        selections=normalize_selections(task,selections)
        result.append((task, selections, build_input(task, selections)))
    return result


def extract(project_id, run_id, requests, api=None, resume=False, plot_options=None):
    """api is cli.dos, shared connection/output functions are injected for testing."""
    if api is None:
        from cli import dos as api
    requests = [(str(task), normalize_selections(task,selections), build_input(str(task), selections)) for task, selections in requests]
    if not requests:
        return True
    from core.run import RUN_RE
    if not RUN_RE.fullmatch(run_id):
        raise ValueError("无效 DOS run")
    manifest_path, data = api._read_manifest(project_id, run_id)
    if not data:
        api.fail('run.json 不存在，请先准备 DOS')
        return False
    remote = data.get('remote_directory') or data.get('remote_planned')
    if not remote:
        api.fail('run.json 缺少远端目录')
        return False
    success = True
    for task, selections, stdin in requests:
        receipt = manifest_root(manifest_path)/'.run/logs/workflow'/('dos-'+result_folder_name(task,selections)+'.json')
        if resume and receipt.is_file():
            saved=json.loads(receipt.read_text())
            if saved.get('extracted'):
                from postprocess.service import plot_run
                plotted=plot_run(manifest_root(manifest_path),'dos',saved['export_id'],options=plot_options)
                if plotted['status']!='completed':
                    success=False;api.fail(plotted.get('error','出图失败'))
                continue
        batch_success = True
        local, remote_output = reserve_result_folder(
            manifest_root(manifest_path) / 'output' / 'vaspkit',
            remote.rstrip('/') + '/postprocess',
            result_folder_name(task, selections), api.run_server_exec,
        )
        log_directory = manifest_root(manifest_path) / '.run/logs' / 'vaspkit' / local.name
        log_directory.mkdir(parents=True, exist_ok=False)
        # Symlink large source files. Never overwrite prior DOS or extracted data.
        script = f'''
import json, pathlib, subprocess
source = pathlib.Path({remote!r})
out = pathlib.Path({remote_output!r})
for name in ('INCAR', 'POSCAR', 'DOSCAR'):
    if not (source/name).is_file() or not (source/name).stat().st_size:
        raise RuntimeError('缺少 DOS 输入结果: ' + name)
if not (source/'OUTCAR').is_file() or 'General timing and accounting' not in (source/'OUTCAR').read_text(errors='replace')[-30000:]:
    raise RuntimeError('DOS 尚未正常结束，请先检查 OUTCAR')
assert out.is_dir(), "结果目录尚未预留"
for name in ('INCAR', 'POSCAR', 'DOSCAR', 'OUTCAR', 'PROCAR', 'POTCAR', 'KPOINTS', 'EIGENVAL', 'FERMI_ENERGY.in'):
    if (source/name).is_file():
        (out/name).symlink_to(source/name)
try:
    with (out/'vaspkit.log').open('w') as log:
        proc = subprocess.run(['vaspkit'], input={stdin!r}, universal_newlines=True, cwd=out, stdout=log, stderr=subprocess.STDOUT, timeout=120)
finally:
    for name in ('INCAR', 'POSCAR', 'DOSCAR', 'OUTCAR', 'PROCAR', 'POTCAR', 'KPOINTS', 'EIGENVAL', 'FERMI_ENERGY.in'):
        if (out/name).is_symlink(): (out/name).unlink()
files = [p.name for p in out.iterdir() if not p.is_symlink() and p.is_file() and p.stat().st_size]
logdir = source/'.run/logs'/'vaspkit'/out.name
logdir.mkdir(parents=True, exist_ok=True)
for name in files:
    if name.endswith('.log') or name == 'SELECTED_ATOMS_LIST':
        (out/name).rename(logdir/name)
prefix = {{'111':'TDOS', '113':'PDOS_', '114':'PDOS_SUM', '115':'PDOS_USER'}}[{task!r}]
ok = proc.returncode == 0 and any(n.startswith(prefix) and n.endswith('.dat') for n in files)
print('__EXPORT_JSON__' + json.dumps({{'ok':ok, 'files':files}}))
'''
        command = 'python3 -c ' + shlex.quote(script)
        api.step(f'VASPKIT {task} · {TASKS[task]}')
        rc, stdout, stderr = api.run_server_exec(command, timeout=180)
        result = next((line[len('__EXPORT_JSON__'):] for line in stdout.splitlines() if line.startswith('__EXPORT_JSON__')), None)
        report = {'created_at': datetime.now().astimezone().isoformat(timespec='seconds'), 'source_run': run_id, 'task': task, 'selections': selections, 'remote_directory': remote_output, 'local_directory': str(local), 'log_directory': str(log_directory), 'stdin': stdin, 'downloads': {}}
        if not result or rc:
            api.fail(f'提取失败：{stderr or stdout}')
            success = False
            batch_success = False
        else:
            response = json.loads(result)
            if not response['ok']:
                api.fail('VASPKIT 未生成所需文件，请查看下载的 vaspkit.log')
                success = False
                batch_success = False
            for name in response['files']:
                if Path(name).name != name:
                    raise ValueError('无效输出文件名')
                is_log = name.endswith('.log') or name == 'SELECTED_ATOMS_LIST'
                is_data = name == 'FERMI_ENERGY' or (name.endswith('.dat') and name.startswith(('TDOS', 'ITDOS', 'PDOS_', 'IPDOS_')))
                if not (is_log or is_data):
                    continue  # Never download source calculation files into exports.
                target = log_directory if is_log else local
                remote_file = (remote.rstrip('/') + '/.run/logs/vaspkit/' + local.name if target == log_directory else remote_output) + '/' + name
                downloaded = bool(api.download_file(remote_file, target / name) and (target/name).is_file() and (target/name).stat().st_size)
                report['downloads'][name] = downloaded
                if not downloaded:
                    success = False
                    batch_success = False
                    api.warn(f'{name} 下载失败')
        (log_directory / 'export.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
        print(f'  本地数据: {local}\n  日志记录: {log_directory}')
        if batch_success:
            if resume:
                from core.workflow import atomic_json
                atomic_json(receipt,{'extracted':True,'export_id':local.name,'source_run':run_id})
            from postprocess.service import plot_run
            plotted = plot_run(manifest_root(manifest_path), 'dos', local.name,options=plot_options)
            if plotted['status'] != 'completed':
                api.fail('DOS 数据已保留，出图失败：'+plotted.get('error', '请查看出图记录'))
                success = False

    return success
