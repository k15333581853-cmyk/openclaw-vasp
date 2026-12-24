"""Submit explicit COHP runs; LOBSTER requires the second VASP run to finish."""
from core import project,run,cohp
from remote.python_exec import run_python


def submit(project_id,component,run_id,lobster=False):
    from core import task_control, workflow
    with workflow.lock(task_control.root(project_id), "submission", blocking=True):
        folder=cohp.run_path(project.local_project_root(project_id),cohp.component_name(component),run_id)
        task_control.require_run_enabled(folder)
        return _submit(project_id,component,run_id,lobster)


def _submit(project_id,component,run_id,lobster=False):
    if project.sanitize_project_id(project_id)!=project_id:raise ValueError('项目名无效')
    component=cohp.component_name(component)
    if lobster and component!='03_cohp':raise ValueError('LOBSTER 只能在第三步运行')
    data=project.load(project_id);folder=cohp.run_path(project.local_project_root(project_id),component,run_id)
    m=run.read_manifest(folder);remote=cohp.remote_path(data['remote_root'],component,run_id)
    if m.get('remote_directory')!=remote:raise ValueError('本地与远端 run 不一致')
    key='lobster_job_id' if lobster else 'vasp_job_id'
    if m.get(key) or (not lobster and m.get('job_id')):
        return {'job_id':m.get(key) or m['job_id'],'recovered':True}
    if not lobster and m.get('status')!='prepared':raise ValueError('只能提交已准备的单点 run')
    if lobster and m.get('status')!='prepared':raise ValueError('请先准备第三步 LOBSTER 输入')
    if not lobster and component=='03_cohp':raise ValueError('第三步只能提交 LOBSTER')
    name='lobster' if lobster else 'vasp';pbs='lobster.pbs' if lobster else 'runvasp.pbs'
    hashes={n:v['sha256'] for n,v in m['input_files'].items()}
    script=rf'''
def operation():
 from pathlib import Path
 import json,subprocess,re
 p=Path({remote!r});record=p/'.run'/({name!r}+'-submission.json');intent=p/'.run'/({name!r}+'-submission.lock')
 if record.exists():
  print('__COHP_SUBMITTED__'+record.read_text());return
 if {lobster!r}:
  source=Path({m.get('source_second_remote',remote)!r})
  t=(source/'OUTCAR').read_text(errors='replace')
  if 'General timing and accounting' not in t[-30000:] or 'aborting loop because EDIFF is reached' not in t:raise RuntimeError('第二次单点尚未正常收敛结束，不能运行 LOBSTER')
 from pathlib import Path
 import hashlib,json,re,subprocess
 p=Path({remote!r})
 for n,digest in {hashes!r}.items():
  if hashlib.sha256((p/n).read_bytes()).hexdigest()!=digest:raise RuntimeError('输入校验失败 '+n)
 if {lobster!r}:
  t=(Path({m.get('source_second_remote',remote)!r})/'OUTCAR').read_text(errors='replace')
  if 'General timing and accounting' not in t[-30000:] or 'aborting loop because EDIFF is reached' not in t:raise RuntimeError('第二次单点尚未正常收敛结束，不能运行 LOBSTER')
  values=re.findall(r'number of bands\s+NBANDS\s*=\s*(\d+)',t,re.I) or re.findall(r'\bNBANDS\s*=\s*(\d+)',t)
  if set(map(int,values))!={{{m.get('requested_nbands',0)!r}}}:raise RuntimeError('第二次单点实际 NBANDS 与翻倍目标不一致')
  for n in ['WAVECAR','CHGCAR']:
   if not (p/n).is_file() or not (p/n).stat().st_size:raise RuntimeError('第二次单点缺少 '+n)
  if (p/'lobsterout').exists() or (p/'COHPCAR.lobster').exists():raise RuntimeError('已有 LOBSTER 结果，拒绝覆盖')
 else:
  if (p/'OUTCAR').exists():raise RuntimeError('已有 VASP 结果，拒绝覆盖')
 q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
 if q.returncode:raise RuntimeError('PBS 查询失败，不能核对提交')
 jobs=[]
 for block in re.split(r'(?m)^Job Id:\s*',q.stdout)[1:]:
  work=re.search(r'PBS_O_WORKDIR=([^,\s]+)',re.sub(r'\n\t','',block))
  if work and work[1]==str(p):jobs.append(block.splitlines()[0].strip())
 if len(jobs)>1:raise RuntimeError('多个 PBS 匹配当前 run')
 if jobs:
  result={{'job_id':jobs[0],'kind':{name!r},'remote_directory':str(p)}};record.write_text(json.dumps(result));print('__COHP_SUBMITTED__'+json.dumps(result));return
 if intent.exists():raise RuntimeError('提交结果未知，禁止再次 qsub，需核对 PBS 历史')
 (p/'.run').mkdir(exist_ok=True)
 with (p/'.run'/({name!r}+'-submission.lock')).open('x') as f:f.write('submitting')
 r=subprocess.run(['qsub',{pbs!r}],cwd=str(p),stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
 if r.returncode:
  (p/'.run'/({name!r}+'-submission.lock')).unlink();raise RuntimeError('qsub 失败：'+r.stderr)
 jid=r.stdout.strip()
 if not re.fullmatch(r'[0-9]+(?:[.][A-Za-z0-9_.-]+)?',jid):raise RuntimeError('无法解析 qsub 输出 '+jid)
 result={{'job_id':jid,'kind':{name!r},'remote_directory':str(p)}}
 (p/'.run'/({name!r}+'-submission.json')).write_text(json.dumps(result))
 print('__COHP_SUBMITTED__'+json.dumps(result))
operation()
'''
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open()
    try:
        result=run_python(session,script,'__COHP_SUBMITTED__',timeout=70)
        m[key]=result['job_id'];m['job_id']=result['job_id'];m['status']=name+'_submitted'
        m.setdefault('timestamps',{})[name+'_submitted_at']=run.now();run.write_manifest(folder,m)
        session.download(remote+'/.run/'+name+'-submission.json',run.log_dir(folder)/(name+'-submission.json'))
        print(f'已提交 {component}/{run_id} {name}，PBS {result["job_id"]}')
        return result
    finally:session.close()
