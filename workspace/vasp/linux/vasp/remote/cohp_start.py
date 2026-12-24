"""Launch the complete COHP sequence, with parameters selected once at the start."""
import json,subprocess,sys
from pathlib import Path
from core import project,run,cohp
from stages.cohp import prepare
from remote.cohp_submit import submit


def start(project_id,pairs,emin=-5,emax=5,opt_run=None):
    # Validate parameters before allocating/submitting any calculation.
    normalized=cohp.validate_pairs(pairs,10**9)
    cohp.lobsterin_text(normalized,emin,emax)
    manifest=prepare(project_id,opt_run)
    first=manifest['run_id']
    folder=cohp.run_path(project.local_project_root(project_id),'singlepoint',first)
    from ase.io import read
    natoms=len(read(run.input_dir(folder)/'POSCAR',format='vasp'))
    normalized=cohp.validate_pairs(normalized,natoms)
    pairs=','.join(f'{a}-{b}' for a,b in normalized)
    here=run.log_dir(folder)/'pipeline';here.mkdir(exist_ok=True)
    command=[sys.executable,str(Path(__file__).with_name('cohp_pipeline.py')),project_id,
             '--first-run',first,'--pairs',pairs,'--emin',str(emin),'--emax',str(emax)]
    (here/'launch.json').write_text(json.dumps({'command':command,'created_at':run.now()},ensure_ascii=False,indent=2)+'\n')
    submit(project_id,'singlepoint',first)
    with (here/'pipeline.log').open('ab') as log:
        process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                 start_new_session=True,cwd=str(Path(__file__).resolve().parents[3]))
    (here/'process.json').write_text(json.dumps({'pid':process.pid,'started_at':run.now()})+'\n')
    print(f'已启动全流程：01_singlepoint/{first} → 第二次单点 → LOBSTER → 提取结果和绘图。')
    print('后台继续运行，退出菜单不会中断；电脑需保持开机联网。')
    return manifest
