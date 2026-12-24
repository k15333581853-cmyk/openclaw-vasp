"""Reconciled PBS submission, bounded remote inspection and resumable collection."""
from pathlib import Path
from core import run
from remote.python_exec import run_python


def remote_call(script, marker='__WORKFLOW__', timeout=120):
    from server_sync import JumpSession,load_config
    s=JumpSession(load_config());s.open()
    try:return run_python(s,script,marker,timeout=timeout)
    finally:s.close()


def submit(folder, remote, input_dir=None, copies=None):
    from core import task_control, workflow
    pid=run.read_manifest(Path(folder))["project_id"]
    with workflow.lock(task_control.root(pid), "submission", blocking=True):
        task_control.require_run_enabled(folder)
        return _submit(folder,remote,input_dir,copies)


def _submit(folder, remote, input_dir=None, copies=None):
    """Never repeat qsub after an ambiguous response. Recover by receipt/workdir."""
    folder=Path(folder);m=run.read_manifest(folder)
    candidate=Path(remote)
    if not candidate.is_absolute() or '..' in candidate.parts:raise ValueError('远端目录无效')
    if m.get('job_id'):
        return {'job_id':m['job_id'],'recovered':True}
    inputs=Path(input_dir) if input_dir else run.input_dir(folder)
    names=[n for n in ('POSCAR','INCAR','KPOINTS','POTCAR','runvasp.pbs','vdw_kernel.bindat') if (inputs/n).is_file()]
    if not all(n in names for n in ('POSCAR','INCAR','KPOINTS','POTCAR','runvasp.pbs')):raise ValueError('提交输入不完整')
    hashes={n:run.sha256(inputs/n) for n in names}
    from core.incar import parse
    spin=parse(inputs/'INCAR').get('ISPIN','1').split()[0]
    if m.get('input_files'):
        for n,h in hashes.items():
            recorded=m['input_files'].get(n,{}).get('sha256')
            if recorded and recorded!=h:raise ValueError('输入已修改，请新建 run：'+n)
    script=f'''
from pathlib import Path
import json,subprocess,re
p=Path({remote!r});p.mkdir(parents=True,exist_ok=True);control=p/'.run';control.mkdir(exist_ok=True);(control/'logs').mkdir(exist_ok=True)
receipt=control/'workflow-submission.json';intent=control/'workflow-submission.intent'
def emit(v):print('__WORKFLOW__'+json.dumps(v))
if receipt.exists():emit(dict(json.loads(receipt.read_text()),mode='recovered'))
else:
 q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
 if q.returncode:raise RuntimeError('PBS 查询失败，不能判断是否已提交：'+q.stderr)
 jobs=[]
 for block in re.split(r'(?m)^Job Id:\\s*',q.stdout)[1:]:
  text=re.sub(r'\\n\\t','',block)
  work=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',text)
  if work and work[1]==str(p):jobs.append(block.splitlines()[0].strip())
 if len(jobs)>1:raise RuntimeError('多个任务匹配，拒绝自动处理')
 if jobs:
  result={{'job_id':jobs[0]}};receipt.write_text(json.dumps(result));emit(dict(result,mode='recovered'))
 elif intent.exists() or (p/'OUTCAR').exists():raise RuntimeError('提交结果未知或目录已有结果，保留原 run，禁止重复提交；需核对 PBS 历史')
 else:emit({{'mode':'upload'}})
'''
    probe=remote_call(script)
    if probe['mode']=='upload':
        from server_sync import JumpSession,load_config
        s=JumpSession(load_config());s.open()
        try:
            # Upload into an unused run only; no computation or intent exists.
            for n in names:s.upload(inputs/n,remote+'/'+n)
            script=f'''
from pathlib import Path
import json,hashlib,subprocess,re,shutil
p=Path({remote!r});control=p/'.run';intent=control/'workflow-submission.intent';receipt=control/'workflow-submission.json'
for n,h in {hashes!r}.items():
 if hashlib.sha256((p/n).read_bytes()).hexdigest()!=h:raise RuntimeError('输入哈希不匹配 '+n)
for name,source in {copies or {}!r}.items():
 src=Path(source)
 if not src.is_file() or not src.stat().st_size:raise RuntimeError('依赖缺失 '+str(src))
 out=(src.parent/'OUTCAR').read_text(errors='replace')
 if 'General timing and accounting' not in out[-30000:] or 'aborting loop because EDIFF is reached' not in out:raise RuntimeError('上游未正常收敛')
 if {spin!r}=='2':
  spins=re.findall(r'ISPIN\\s*=\\s*(\\d+)',out);lmax=re.findall(r'LMAXMIX\\s*=\\s*(\\d+)',out)
  if not spins or spins[-1]!='2' or not lmax or int(lmax[-1])<4:raise RuntimeError('自旋 DOS 依赖需要 ISPIN=2 且 LMAXMIX>=4')
 shutil.copy2(src,p/name)
if {m.get('stage')!r} in ('band','06_band'):
 if not (p/'CHGCAR').is_file() or (p/'CHGCAR').stat().st_size!={m.get('chgcar',{}).get('size',0)!r}:raise RuntimeError('Band CHGCAR 来源或大小不符')
with intent.open('x') as f:f.write('qsub outcome pending')
r=subprocess.run(['qsub','runvasp.pbs'],cwd=str(p),stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
if r.returncode:
 intent.unlink();raise RuntimeError('qsub 明确失败：'+r.stderr)
jid=r.stdout.strip()
if not re.fullmatch(r'[0-9]+(?:[.][A-Za-z0-9_.-]+)?',jid):raise RuntimeError('qsub 输出不明，禁止盲目重试')
result={{'job_id':jid}};temp=receipt.with_suffix('.tmp');temp.write_text(json.dumps(result));temp.replace(receipt)
print('__WORKFLOW__'+json.dumps(result))
'''
            result=run_python(s,script,'__WORKFLOW__',timeout=180)
        finally:s.close()
    else:result=probe
    run.update_manifest(folder,job_id=result['job_id'],remote_directory=remote,status='submitted')
    return result


def inspect(remote, stage):
    script=f'''
from pathlib import Path
import json,subprocess,re
p=Path({remote!r})
q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
if q.returncode:raise RuntimeError('PBS 查询失败：'+q.stderr)
active=False
for block in re.split(r'(?m)^Job Id:\\s*',q.stdout)[1:]:
 text=re.sub(r'\\n\\t','',block);work=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',text)
 if work and work[1]==str(p):active=True
def read(n):
 f=p/n
 if not f.is_file():return ''
 with f.open('rb') as stream:
  stream.seek(max(0,f.stat().st_size-200000));return stream.read().decode(errors='replace')
t=read('OUTCAR');v=read('vasp.out')+'\\n'+read('batch.err')
normal='General timing and accounting' in t
converged=('reached required accuracy' in t) if {stage!r}=='opt' else ('aborting loop because EDIFF is reached' in t or ({stage!r}=='band' and normal))
fatal=bool(re.search(r'VERY BAD NEWS|ZBRENT: fatal|BRMIX: very serious|segmentation fault|MPI_ABORT',v,re.I))
print('__WORKFLOW__'+json.dumps({{'active':active,'normal_end':normal,'converged':converged,'fatal':fatal,'remote':str(p)}}))
'''
    return remote_call(script,timeout=60)


def collect(folder,remote,names):
    from server_sync import JumpSession,load_config
    s=JumpSession(load_config());s.open();folder=Path(folder)
    try:
        for name in names:
            target=(run.log_dir(folder) if name in ('vasp.out','OSZICAR','batch.out','batch.err') else run.output_dir(folder))/name;target.parent.mkdir(parents=True,exist_ok=True)
            if target.is_file() and target.stat().st_size:continue
            partial=target.with_name(target.name+'.partial')
            s.download(remote+'/'+name,partial)
            if not partial.is_file() or not partial.stat().st_size:raise RuntimeError('归档文件为空 '+name)
            partial.replace(target)
    finally:s.close()
    return {'files':names}
