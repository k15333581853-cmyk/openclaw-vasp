"""Read-only PBS/result observation. No manifest writes, downloads or job actions."""
from pathlib import PurePosixPath
from core import run


def parse_progress(oszicar, outcar, stdout=''):
    """Read counters only; RMM/DAV iterations are not ionic steps."""
    import re
    import math
    text = oszicar if oszicar.strip() else stdout
    ionic = list(re.finditer(r'(?m)^\s*(\d+)\s+F=\s*([-+\d.Ee]+)\s+E0=\s*([-+\d.Ee]+)', text))
    electronic = list(re.finditer(r'(?m)^\s*(DAV|RMM|CG|DMP|DIIS)\s*:\s*(\d+)\s+', text))
    headers = list(re.finditer(r'Iteration\s+(\d+)\s*\(\s*(\d+)\s*\)', outcar))
    completed = int(ionic[-1][1]) if ionic else None
    current = int(headers[-1][1]) if headers else completed
    if electronic and ionic and electronic[-1].start() > ionic[-1].start():
        current = max(current or 0, completed + 1)
    energy = float(ionic[-1][2]) if ionic else None
    if energy is not None and not math.isfinite(energy):
        energy = None
    return dict(completed_ionic_steps=completed, ionic_step=current,
                electronic_iteration=int(electronic[-1][2]) if electronic else None,
                electronic_algorithm=electronic[-1][1] if electronic else None,
                last_ionic_free_energy_ev=energy,
                source='OSZICAR' if oszicar.strip() else 'vasp.out' if stdout.strip() else None)

QUEUE_STATUS = {'Q': 'queued', 'R': 'running', 'E': 'exiting', 'H': 'held',
                'W': 'waiting', 'S': 'suspended', 'T': 'active', 'B': 'running'}


def classify(snapshot, recorded_status=None):
    state = snapshot.get('queue_state')
    if state in QUEUE_STATUS: return QUEUE_STATUS[state]
    if snapshot.get('active'): return 'active'
    if state and state not in ('C', 'F'): return 'unknown'
    if snapshot.get('fatal'): return 'failed'
    if snapshot.get('normal_end'):
        if snapshot.get('kind') == 'lobster': return 'completed'
        if snapshot.get('converged') is False: return 'unconverged'
        if snapshot.get('converged') is True: return 'completed'
        return 'unknown'
    if recorded_status == 'cancelled': return 'cancelled'
    if snapshot.get('job_id') or snapshot.get('has_outcar'): return 'incomplete'
    return 'prepared' if recorded_status in ('prepared', 'ready') else 'unknown'


def status_script(remote, stage, component=None, job_id=None):
    from inspect import getsource
    p = PurePosixPath(remote)
    if not p.is_absolute() or '..' in p.parts: raise ValueError('远端目录无效')
    # Fixed read-only script. qstat matching uses workdir, never job name alone.
    return f'''
from pathlib import Path
import json,subprocess,re
{getsource(parse_progress)}
p=Path({remote!r});stored={job_id!r}
if not p.is_dir():raise RuntimeError('远端 run 目录不存在')
q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=20)
if q.returncode:raise RuntimeError('PBS 查询失败，状态未知')
matched=[]
for block in re.split(r'(?m)^Job Id:\\s*',q.stdout)[1:]:
 joined=re.sub(r'\\n\\t','',block)
 work=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',joined)
 jid=block.splitlines()[0].strip()
 state=re.search(r'job_state\\s*=\\s*(\\S+)',block)
 if stored and jid==stored and (not work or work[1]!=str(p)):
  raise RuntimeError('任务编号与工作目录不一致，拒绝匹配')
 if work and work[1]==str(p):matched.append((jid,state[1] if state else '?'))
if len(matched)>1:raise RuntimeError('多个 PBS 任务匹配同一目录，状态未知')
if matched and stored and matched[0][0]!=stored:raise RuntimeError('目录内任务与记录编号不一致')
def tail(name):
 f=p/name
 if not f.is_file():return ''
 with f.open('rb') as stream:
  stream.seek(max(0,f.stat().st_size-262144));return stream.read().decode(errors='replace')
t=tail('OUTCAR')
l=tail('lobsterout')+'\\n'+tail('.run/logs/lobster/lobsterout')
stdout=tail('vasp.out')
errors=stdout+'\\n'+tail('batch.err')+'\\n'+tail('.run/logs/batch.err')
lobster={stage == 'cohp' and component == '03_cohp'!r}
normal=bool(re.search(r'finished in\\s+\\d+',l,re.I)) if lobster else ('General timing and accounting' in t)
converged=None if lobster else (('reached required accuracy' in t) if {stage!r}=='opt' else ('aborting loop because EDIFF is reached' in t or ({stage!r}=='band' and normal)))
fatal=bool(re.search(r'VERY BAD NEWS|ZBRENT: fatal|BRMIX: very serious|segmentation fault|MPI_ABORT|Error EDDDAV',errors,re.I)) or (lobster and bool(re.search(r'(?m)^.*\\bERROR\\b',l)))
names=['OUTCAR','CONTCAR','CHGCAR','DOSCAR','EIGENVAL','ELFCAR','CHGDIFF.vasp','ACF.dat','COHPCAR.lobster','ICOHPLIST.lobster']
files={{n:(p/n).is_file() and (p/n).stat().st_size>0 for n in names}}
progress=None if lobster else parse_progress(tail('OSZICAR'),t,stdout)
print('__QUERY_STATUS__'+json.dumps(dict(kind='lobster' if lobster else 'vasp',job_id=matched[0][0] if matched else stored,queue_state=matched[0][1] if matched else None,normal_end=normal,converged=converged,fatal=fatal,has_outcar=files['OUTCAR'],files=files,remote=str(p),progress=progress)))
'''


def observe(remote, stage, component=None, job_id=None):
    from remote.workflow_jobs import remote_call
    result = remote_call(status_script(remote, stage, component, job_id),
                         marker='__QUERY_STATUS__', timeout=45)
    result['checked_at'] = run.now()
    return result
