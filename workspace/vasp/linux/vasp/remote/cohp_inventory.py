"""Read-only upstream discovery and collision-free COHP run numbering."""
from core import run,cohp
from remote.python_exec import run_python


def resolve(session,remote_root,local_root,component,source_run=None,run_id=None,allow_unconverged_opt=False):
    source_stage={'singlepoint':'01_opt','second':'08_cohp/01_singlepoint','cohp':'08_cohp/02_singlepoint'}[component]
    destination='08_cohp/'+cohp.component_name(component)
    script=f'''
from pathlib import Path
import re,json
root=Path({remote_root!r})
def entries(stage):
 return sorted([p.name for p in (root/stage).glob('run-*') if re.match(r'^run-\\d+$',p.name)],key=lambda n:int(n[4:]))
ready=[]
for rid in entries({source_stage!r}):
 p=root/{source_stage!r}/rid
 if p.is_symlink() or not p.is_dir():continue
 names={{'singlepoint':['CONTCAR','POTCAR','OUTCAR','runvasp.pbs'],'second':['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs','OUTCAR'],'cohp':['WAVECAR','CHGCAR','POSCAR','CONTCAR','POTCAR','INCAR','KPOINTS','OUTCAR','vasprun.xml']}}[{component!r}]
 if not all((p/n).is_file() and (p/n).stat().st_size for n in names):continue
 text=(p/'OUTCAR').read_text(errors='replace')
 if 'General timing and accounting' not in text[-30000:]:continue
 if {component!r}=='singlepoint':
  if 'reached required accuracy' not in text and not {allow_unconverged_opt!r}:continue
 elif 'aborting loop because EDIFF is reached' not in text:continue
 ready.append(rid)
print('__COHP_INVENTORY__'+json.dumps({{'ready':ready,'occupied':entries({destination!r})}}))
'''
    inventory=run_python(session,script,'__COHP_INVENTORY__')
    if source_run is None:
        if not inventory['ready']:raise ValueError('没有已完成且输入齐全的来源：'+source_stage)
        source_run=inventory['ready'][-1]
    local=[p.name for p in cohp.component_path(local_root,component).glob('run-*') if run.RUN_RE.fullmatch(p.name)]
    occupied=set(local)|set(inventory['occupied'])
    if run_id is not None and run_id in occupied:raise ValueError('目标 run 已存在，不能覆盖：'+run_id)
    run_id=run_id or f"run-{max([int(n[4:]) for n in occupied],default=0)+1:03d}"
    print(f'自动来源：{source_stage}/{source_run}；目标：{destination}/{run_id}')
    return source_run,run_id
