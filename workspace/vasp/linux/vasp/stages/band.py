"""Prepare a band run from one pinned, completed static-SCF run."""
import argparse
import base64
import json
import math
import re
import shutil
import sys
import zlib
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parents[1]
for path in (TOOLS_ROOT, TOOLS_ROOT.parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
from core import project, run
from core.incar import parse, set_parameters
from remote.band_inventory import scan

STAGE = 'band'
STAGE_DIRECTORY = '06_band'


def patch_incar(path):
    # Tetrahedra from a uniform SCF mesh cannot be used on a line-mode path.
    # NPAR takes precedence over NCORE; drop inherited active NPAR assignments.
    text=re.sub(r'(?im)(^|;)[ \t]*NPAR[ \t]*=[^;#!\n]*','',path.read_text())
    path.write_text(text)
    set_parameters(path, {'ICHARG': '11', 'LORBIT': '11', 'ISMEAR': '0', 'NCORE': '8'})


def validate_kpath(path):
    lines = [line.strip() for line in path.read_text().splitlines() if line.strip()]
    if len(lines) < 6 or int(lines[1].split()[0]) < 2 or not lines[2].lower().startswith('l') or not lines[3].lower().startswith('r'):
        raise ValueError('VASPKIT 未生成有效的 reciprocal line-mode KPATH.in')
    if len(lines[4:]) % 2:
        raise ValueError('KPATH 路径端点不是成对出现')
    for line in lines[4:]:
        coords = [float(v) for v in line.split()[:3]]
        if len(coords) != 3 or any(not math.isfinite(v) for v in coords):
            raise ValueError('KPATH 坐标无效')


def static_runs(project_id):
    root = project.local_project_root(project_id)
    return run.list_runs(root, 'static')


def next_band_run(local_runs,remote_runs):
    occupied=[int(x[4:]) for x in set(local_runs)|set(remote_runs) if run.RUN_RE.fullmatch(x)]
    return f'run-{max(occupied,default=0)+1:03d}'


def prepare(project_id, static_run=None, run_id=None):
    if project.sanitize_project_id(project_id)!=project_id:
        raise ValueError('项目名无效')
    if static_run is not None and not run.RUN_RE.fullmatch(static_run):raise ValueError('源静态 run 无效')
    if run_id is not None and not run.RUN_RE.fullmatch(run_id):raise ValueError('Band run 无效')
    data=project.load(project_id);root=project.local_project_root(project_id)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open();folder=None
    try:
        inventory=scan(session,data['remote_root'])
        if static_run is None:
            available=inventory['completed_static_runs']
            if not available:raise ValueError('服务器没有输入齐全且正常收敛的静态 run，请先完成静态计算')
            static_run=max(available,key=lambda x:int(x[4:]))
        source=run.remote_run_path(data['remote_root'],'static',static_run)
        local_source=run.run_path(root,'static',static_run)
        if run.manifest_path(local_source).is_file():
            source_manifest=run.read_manifest(local_source)
            recorded=source_manifest.get('remote_directory') or source_manifest.get('remote_planned')
            if recorded and recorded!=source:raise ValueError('静态记录的远端目录与项目/阶段/run 不一致')
        local_runs=sorted([p.name for p in run.stage_path(root,'band').glob('run-*') if run.RUN_RE.fullmatch(p.name)],key=lambda x:int(x[4:]))
        remote_runs=inventory['band_runs']
        if run_id is None:run_id=next_band_run(local_runs,remote_runs)
        elif run_id in local_runs or run_id in remote_runs:raise ValueError('Band 编号已在本地或远端存在，不覆盖旧 run')
        print(f'自动扫描：源静态 02_static/{static_run}；新 Band 06_band/{run_id}（本地/远端统一编号）')
        # Check source data on the server rather than trusting the local status flag.
        check = f'''
import pathlib,json,re,hashlib
p=pathlib.Path({source!r})
for n in ['POSCAR','CHGCAR','INCAR','POTCAR','OUTCAR','runvasp.pbs']:
 if not (p/n).is_file() or not (p/n).stat().st_size: raise RuntimeError('源静态缺少 '+n)
t=(p/'OUTCAR').read_text(errors='replace')
if 'General timing and accounting' not in t[-30000:] or 'aborting loop because EDIFF is reached' not in t: raise RuntimeError('源静态未正常收敛结束')
print('__SOURCE__'+json.dumps({{'chgcar_size':(p/'CHGCAR').stat().st_size,'poscar_sha256':hashlib.sha256((p/'POSCAR').read_bytes()).hexdigest()}}))
'''
        source_info = _result(session, check, '__SOURCE__')
        run_id, folder = run.create_run(root, 'band', run_id)
        inputs, logs = run.input_dir(folder), run.log_dir(folder)
        remote = run.remote_run_path(data['remote_root'], 'band', run_id)
        manifest = {'schema_version': 2, 'project_id': project_id, 'stage': STAGE_DIRECTORY,
                    'run_id': run_id, 'status': 'preparing', 'job_id': None,
                    'dependencies': [f'02_static/{static_run}'], 'source_static_run': static_run,
                    'source_static_remote': source, 'remote_planned': remote, 'remote_directory': None,
                    'chgcar': {'source': source+'/CHGCAR', 'size': source_info['chgcar_size'], 'storage': 'remote'},
                    'timestamps': {'created_at': run.now()},
                    'allocation': {'local_band_runs':local_runs,'remote_band_runs':remote_runs,'completed_static_runs':inventory['completed_static_runs']}}
        run.write_manifest(folder, manifest)
        script = f'''
import pathlib,shutil,subprocess,json,hashlib
src=pathlib.Path({source!r});dst=pathlib.Path({remote!r})
dst.mkdir(parents=True,exist_ok=False)
logdir=dst/'.run/logs'/'vaspkit-302';logdir.mkdir(parents=True)
shutil.copy2(str(src/'POSCAR'),str(logdir/'POSCAR'))
with (logdir/'vaspkit.log').open('w') as log:
 proc=subprocess.run(['vaspkit'],input='3\\n302\\n0\\n0\\n',universal_newlines=True,cwd=str(logdir),stdout=log,stderr=subprocess.STDOUT,timeout=120)
if not (logdir/'KPATH.in').is_file() or not (logdir/'KPATH.in').stat().st_size: raise RuntimeError('VASPKIT 302 未生成 KPATH.in，请检查 '+str(logdir/'vaspkit.log'))
# Only KPATH is used; generated INCAR/POTCAR/primitive structures are not adopted.
for n in ['POSCAR','INCAR','POTCAR','runvasp.pbs','CHGCAR','vdw_kernel.bindat']:
 if (src/n).is_file(): shutil.copy2(str(src/n),str(dst/n))
shutil.copy2(str(logdir/'KPATH.in'),str(dst/'KPOINTS'))
print('__PREPARED__'+json.dumps({{'logs':[p.name for p in logdir.iterdir() if p.is_file() and p.name in ['vaspkit.log','KPATH.in','HIGH_SYMMETRY_POINTS','PRIMCELL.vasp']], 'optional_inputs':[n for n in ['vdw_kernel.bindat'] if (dst/n).is_file()], 'chgcar_size':(dst/'CHGCAR').stat().st_size,'poscar_sha256':hashlib.sha256((dst/'POSCAR').read_bytes()).hexdigest()}}))
'''
        remote_info = _result(session, script, '__PREPARED__', timeout=240)
        if remote_info['poscar_sha256'] != source_info['poscar_sha256'] or remote_info['chgcar_size'] != source_info['chgcar_size']:
            raise ValueError('复制后的结构或 CHGCAR 与源静态不一致')
        for name in ['POSCAR','INCAR','POTCAR','runvasp.pbs'] + remote_info['optional_inputs']:
            session.download(remote+'/'+name, inputs/name)
        if run.sha256(inputs/'POSCAR') != source_info['poscar_sha256']:
            raise ValueError('本地 POSCAR 校验失败')
        vlogs = logs/'vaspkit-302';vlogs.mkdir()
        for name in remote_info['logs']:
            session.download(remote+'/.run/logs/vaspkit-302/'+name, vlogs/name)
        validate_kpath(vlogs/'KPATH.in')
        if (vlogs/'PRIMCELL.vasp').exists():
            from ase.io import read
            import numpy as np
            original=read(inputs/'POSCAR',format='vasp');primitive=read(vlogs/'PRIMCELL.vasp',format='vasp')
            if len(original)!=len(primitive) or not np.allclose(original.cell.array,primitive.cell.array,atol=1e-5,rtol=1e-6):
                raise ValueError('302 的标准化晶胞与源 POSCAR 不同；不能直接混用原 CHGCAR，需要确认 k 路径坐标基准')
        shutil.copy2(vlogs/'KPATH.in', inputs/'KPOINTS')
        patch_incar(inputs/'INCAR')
        pbs_name=f'{project_id}-band-{run_id}'
        pbs=inputs/'runvasp.pbs'
        pbs.write_text(re.sub(r'#PBS\s+-N\s+\S+', '#PBS -N '+pbs_name, pbs.read_text(), count=1))
        # Upload only patched small text files; keep CHGCAR server-side.
        text_files={name:(inputs/name).read_text() for name in ['INCAR','runvasp.pbs']}
        finish=f'''
import pathlib,json
p=pathlib.Path({remote!r})
for name,text in {text_files!r}.items(): (p/name).write_text(text)
print('__UPDATED__'+json.dumps(True))
'''
        _result(session,finish,'__UPDATED__')
        manifest.update(status='prepared',remote_directory=remote,pbs_name=pbs_name,
                        input_files={p.name:{'path':'input/'+p.name,'sha256':run.sha256(p)} for p in inputs.iterdir() if p.is_file()},
                        parallelization={'NCORE':8},kpoints_source='VASPKIT 3 -> 302 -> KPATH.in', kpath_reference='.run/logs/vaspkit-302/KPATH.in')
        manifest['timestamps']['prepared_at']=run.now()
        run.write_manifest(folder,manifest)
        print(f'已准备 {folder}\n远端: {remote}\nCHGCAR 已在远端从 {static_run} 复制；未提交计算。')
        return manifest
    except BaseException as exc:
        if folder is not None:
            run.update_manifest(folder,status='prepare_failed',error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        session.close()


def _result(session, script, marker, timeout=120):
    """Compress code so a long statement never exceeds the bastion PTY line limit."""
    import shlex
    payload=base64.b64encode(zlib.compress(script.encode())).decode()
    loader='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(payload)+')))'
    out=session.run('python3 -c '+shlex.quote(loader),timeout=timeout)
    line=next((x for x in out.splitlines() if x.startswith(marker)),None)
    if not line:
        raise RuntimeError(out[-1800:] or '远端操作未返回完成标记')
    return json.loads(line[len(marker):])


def main():
    parser=argparse.ArgumentParser(description='06_band 输入准备（不提交任务）')
    parser.add_argument('project_id')
    parser.add_argument('--static-run',required=True,help='明确指定源静态 run，例如 run-001')
    parser.add_argument('--run',help='新 band run 编号，不填则自动分配')
    args=parser.parse_args()
    prepare(args.project_id,args.static_run,args.run)


if __name__=='__main__':
    main()
