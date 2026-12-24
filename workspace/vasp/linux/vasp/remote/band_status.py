"""Read live PBS state and Band outputs for one exact run."""
from core import project,run
from remote.python_exec import run_python


def classify(snapshot,manifest):
    state=snapshot.get('queue_state')
    if snapshot.get('fatal_error'):return 'failed','运行失败，请检查 batch.err / vasp.out'
    active={'Q':('queued','排队中'),'R':('running','运行中'),'E':('exiting','正在退出'),
            'H':('held','已挂起'),'W':('waiting','等待中'),'S':('suspended','已暂停'),'T':('active','正在转移')}
    if state in active:return active[state]
    files=snapshot['files']
    if snapshot['normal_end'] and files['EIGENVAL'] and files['DOSCAR']:return 'completed','已完成，可提取能带结果'
    if snapshot['normal_end']:return 'incomplete','已正常结束，但缺少能带提取文件'
    if manifest.get('status')=='prepare_failed':return 'prepare_failed','输入准备失败'
    if not manifest.get('job_id') and not snapshot.get('job_id'):
        if manifest.get('status')=='cancelled':return 'cancelled','已取消'
        return manifest.get('status','prepared'),'尚未提交'
    return 'incomplete','已退出队列，但未正常结束，请检查 OUTCAR / vasp.out'


def status(project_id,run_id=None):
    if project.sanitize_project_id(project_id)!=project_id:raise ValueError('项目名无效')
    data=project.load(project_id);root=project.local_project_root(project_id)
    if run_id is None:
        available=run.list_runs(root,'band')
        if not available:print('尚无 Band run，请先准备输入。');return None
        run_id=available[-1]
    folder=run.run_path(root,'band',run_id);manifest=run.read_manifest(folder)
    remote=run.remote_run_path(data['remote_root'],'band',run_id)
    recorded=manifest.get('remote_directory') or manifest.get('remote_planned')
    if recorded and recorded!=remote:raise ValueError('运行记录与远端 Band 路径不一致')
    script=rf'''
from pathlib import Path
import json,re,subprocess
p=Path({remote!r});stored={str(manifest.get('job_id') or '')!r};name={manifest.get('pbs_name')!r}
q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=20)
if q.returncode:raise RuntimeError('PBS 状态查询失败：'+q.stderr)
matched=[]
for block in re.split(r'(?m)^Job Id:\s*',q.stdout)[1:]:
 jid=block.splitlines()[0].strip();joined=re.sub(r'\n\t','',block)
 work=re.search(r'PBS_O_WORKDIR=([^,\s]+)',joined)
 n=re.search(r'(?m)^\s*Job_Name\s*=\s*(.+)$',block)
 state=re.search(r'job_state\s*=\s*(\S+)',block)
 identity=(work and work[1]==str(p)) or (not work and n and name and n[1].strip()==name)
 if identity:matched.append({{'job_id':jid,'queue_state':state[1] if state else '?'}})
if len(matched)>1:raise RuntimeError('多个 PBS 任务匹配当前 run，停止状态回写')
def tail(path):
 if not path.is_file():return ''
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-65536));return stream.read().decode(errors='replace')
out=tail(p/'OUTCAR');v=tail(p/'vasp.out');errors=tail(p/'batch.err')+'\n'+v
osz=(p/'OSZICAR').read_text(errors='replace') if (p/'OSZICAR').is_file() else ''
steps=re.findall(r'^\s*(?:DAV|RMM|CG|DMP):\s*(\d+)',osz,re.M)
current=re.findall(r'Iteration\s+\d+\(\s*(\d+)\)',out)
method='OSZICAR'
if not steps:
 steps=re.findall(r'^\s*(?:DAV|RMM|CG|DMP):\s*(\d+)',v,re.M);method='vasp.out' if steps else 'OSZICAR'
result={{'job_id':matched[0]['job_id'] if matched else None,'queue_state':matched[0]['queue_state'] if matched else 'NOT_IN_QUEUE',
'files':{{n:(p/n).is_file() and (p/n).stat().st_size>0 for n in ['EIGENVAL','PROCAR','DOSCAR','OUTCAR']}},
'normal_end':'General timing and accounting' in out,
'fatal_error':bool(re.search(r'forrtl:|segmentation fault|MPI_ABORT|error termination|VERY BAD NEWS|ZBRENT: fatal|BRMIX: very serious|Error EDDDAV',errors,re.I)),
'electronic_iterations':len(steps),'last_iteration':int(steps[-1]) if steps else None,'iteration_source':method,
'current_iteration':int(current[-1]) if current else None,'entered_main_loop':'entering main loop' in v}}
print('__BAND_STATUS__'+json.dumps(result))
'''
    print('正在连接服务器...',flush=True)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open()
    try:snapshot=run_python(session,script,'__BAND_STATUS__',timeout=50)
    finally:session.close()
    code,label=classify(snapshot,manifest);jid=snapshot.get('job_id') or manifest.get('job_id')
    print(f'[{run_id}] {label}\n  PBS: {manifest.get("pbs_name") or "-"}  job_id: {jid or "-"}\n  远端: {remote}\n  queue_state: {snapshot["queue_state"]}')
    files=snapshot['files'];print('  结果: '+'  '.join(n+'='+('有' if files[n] else '无') for n in ['EIGENVAL','PROCAR','DOSCAR','OUTCAR'])+'  正常结束='+('有' if snapshot['normal_end'] else '无'))
    done=snapshot['electronic_iterations'];current=snapshot.get('current_iteration')
    if snapshot['queue_state']=='R' and current is not None and current>done:
        print(f'  实时: 正在第 {current} 次电子迭代；已完成 {done} 次（首步完成前 OSZICAR 可能只有表头）')
    elif snapshot['queue_state']=='R' and not done:
        print('  实时: '+('已进入主循环，等待首步输出' if snapshot.get('entered_main_loop') else '正在初始化，尚未进入电子迭代'))
    else:
        print(f'  实时: {snapshot["iteration_source"]} 已完成 {done} 次电子迭代')

    manifest.update(status=code,remote_status=dict(snapshot,checked_at=run.now()))
    if snapshot.get('job_id'):manifest['job_id']=snapshot['job_id']
    run.write_manifest(folder,manifest)
    return dict(snapshot,status=code,label=label)
