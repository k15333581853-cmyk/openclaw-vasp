"""Inspect remote source readiness and occupied Band run numbers, without mutation."""
from remote.python_exec import run_python


def scan(session,remote_root):
    script=f'''
from pathlib import Path
import re,json
root=Path({remote_root!r})
def entries(stage):
 p=root/stage
 return sorted([x.name for x in p.glob('run-*') if re.match(r'^run-\\d+$',x.name)],key=lambda x:int(x[4:]))
completed=[]
for rid in entries('02_static'):
 p=root/'02_static'/rid
 if p.is_symlink() or not p.is_dir():continue
 if not all((p/n).is_file() and (p/n).stat().st_size for n in ['POSCAR','POTCAR','INCAR','CHGCAR','OUTCAR','runvasp.pbs']):continue
 t=(p/'OUTCAR').read_text(errors='replace')
 if 'General timing and accounting' in t[-30000:] and 'aborting loop because EDIFF is reached' in t:completed.append(rid)
print('__BAND_INVENTORY__'+json.dumps({{'completed_static_runs':completed,'band_runs':entries('06_band')}}))
'''
    return run_python(session,script,'__BAND_INVENTORY__')
