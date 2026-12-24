"""Explicit cancellation of one workflow's pinned jobs; never removes files."""
import os
import signal
import time
from pathlib import Path
from core import run,workflow,project,task_control
from remote.workflow_jobs import remote_call


def cancel_job(folder, job_id=None):
    folder=Path(folder);m=run.read_manifest(folder)
    remote=m.get('remote_directory') or m.get('remote_planned');jid=job_id or m.get('job_id')
    if jid and not remote:raise ValueError('已有 Job ID 但缺少远端目录，不能确认取消')
    if not jid:
        run.update_manifest(folder,status='cancelled')
        return {'cancelled':False,'reason':'未提交','verified_absent':True}
    script=f'''
from pathlib import Path
import json,subprocess,re,time
job={jid!r};directory={remote!r}
q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
if q.returncode:raise RuntimeError('PBS 查询失败，未取消任何任务')
found=[]
for block in re.split(r'(?m)^Job Id:\\s*',q.stdout)[1:]:
 name=block.splitlines()[0].strip()
 if name==job or name.split('.')[0]==job.split('.')[0]:
  work=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',re.sub(r'\\n\\t','',block))
  if not work or work[1]!=directory:raise RuntimeError('任务编号与工作目录不一致，拒绝取消')
  found.append(name)
if len(found)>1:raise RuntimeError('任务不唯一')
if found:
 r=subprocess.run(['qdel',found[0]],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
 if r.returncode:raise RuntimeError('qdel 失败：'+r.stderr)
for attempt in range(10):
 q=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
 if q.returncode:raise RuntimeError('取消后查询失败，状态未知')
 present=any(block.splitlines()[0].strip().split('.')[0]==job.split('.')[0] for block in re.split(r'(?m)^Job Id:\\s*',q.stdout)[1:])
 if not present:break
 time.sleep(.5)
else:raise RuntimeError('qdel 已发出但队列仍有该任务，不能报告全部停止')
print('__WORKFLOW__'+json.dumps({{'cancelled':bool(found),'verified_absent':True,'job_id':job,'remote':directory}}))
'''
    result=remote_call(script)
    workflow.atomic_json(run.log_dir(folder)/'cancellation'/f'{jid}.json',dict(result,checked_at=run.now()))
    run.update_manifest(folder,status='cancelled');return result


def stop_and_cancel(folder):
    folder=Path(folder);state=workflow.read(folder)
    with workflow.lock(task_control.root(state['project_id']), 'submission', blocking=True):
        workflow.atomic_json(folder/'.run/stop.json', {'stopped_at':run.now()})
    if workflow.alive(state):
        pid=state['pid']
        if os.getpgid(pid)!=pid:raise RuntimeError('进程组身份不匹配，拒绝终止')
        os.killpg(pid,signal.SIGTERM)
        for _ in range(50):
            if not workflow.busy(folder):break
            time.sleep(.1)
        if workflow.busy(folder):raise RuntimeError('后台流程尚未退出，未取消远端任务')
    with workflow.lock(folder):
        stage=state['stage'];folders=[folder]
        if stage=='chgdiff':folders=[folder.parent.parent/c/folder.name for c in ('combined','substrate','adsorbate')]
        if stage=='cohp':
            progress=run.log_dir(folder)/'pipeline/progress.json'
            if progress.is_file():
                import json
                saved=json.loads(progress.read_text());base=folder.parent.parent
                for field,component in [('second_run','02_singlepoint'),('cohp_run','03_cohp')]:
                    if saved.get(field):folders.append(base/component/saved[field])
        results=[]
        for p in folders:
            if not run.manifest_path(p).is_file():continue
            workflow.atomic_json(p/'.run/stop.json',{'stopped_at':run.now()})
            m=run.read_manifest(p)
            identifiers=list(dict.fromkeys(m.get(k) for k in ('job_id','vasp_job_id','lobster_job_id') if m.get(k)))
            for jid in identifiers or [None]:
                try:results.append(cancel_job(p,jid))
                except Exception as exc:results.append(dict(status='failed',job_id=jid,folder=str(p),error=str(exc)))
        failed=any(r.get('status')=='failed' for r in results)
        state.update(status='cancel_failed' if failed else 'cancelled',
                     cancellation_results=results,error='部分取消失败，需核对回执' if failed else '用户取消；不删除任何输入输出。重新计算需新建 run。')
        workflow.save(folder,state);return results


def stop_project(project_id):
    """Fence first; then cancel every recorded workflow, never delete data."""
    project.load(project_id)
    fence=task_control.set_enabled(project_id,False)
    results=[]
    try:
        automations=disable_project_automations(project_id)
    except Exception as exc:
        automations=[dict(status='failed',error=str(exc))]
    for path in sorted(project.local_project_root(project_id).glob('**/.run/run.json')):
        folder=path.parents[1]
        try:
            state=run.read_manifest(folder)
            if state.get('project_id')!=project_id:raise ValueError('workflow 项目身份不匹配')
            if state.get('status')=='completed':continue
            if workflow.path(folder).is_file():jobs=stop_and_cancel(folder)
            else:
                workflow.atomic_json(folder/'.run/stop.json',{'stopped_at':run.now()})
                identifiers=list(dict.fromkeys(state.get(k) for k in ('job_id','vasp_job_id','lobster_job_id') if state.get(k)))
                jobs=[cancel_job(folder,jid) for jid in identifiers or [None]]
            results.append(dict(folder=str(folder),status='failed' if any(j.get('status')=='failed' for j in jobs) else 'cancelled',jobs=jobs))
        except Exception as exc:
            results.append(dict(folder=str(folder),status='failed',error=str(exc)))
    return dict(status='failed' if any(r['status']=='failed' for r in results+automations) else 'stopped',
                project_id=project_id,submission_blocked=True,control=fence,
                results=results,automations=automations,files_preserved=True)


def disable_project_automations(project_id):
    """Inspect first, disable only explicit project-bound calculation automation."""
    import json,subprocess,re
    response=subprocess.run(['openclaw','automations','list','--all','--json'],
                            text=True,capture_output=True,timeout=30,check=True)
    jobs=json.loads(response.stdout)['jobs']
    results=[]
    for job in jobs:
        text=json.dumps({'name':job.get('name'),'payload':job.get('payload')},ensure_ascii=False)
        if not re.search(r'(?<![A-Za-z0-9_-])'+re.escape(project_id)+r'(?![A-Za-z0-9_-])',text) or not any(tag in text for tag in ('vasp_workflow.py','progress_card.py','收敛巡检')):
            continue
        if not job.get('enabled'):continue
        result=subprocess.run(['openclaw','automations','disable',job['id']],
                              text=True,capture_output=True,timeout=30)
        results.append(dict(id=job['id'],status='disabled' if result.returncode==0 else 'failed'))
    if results:
        after=subprocess.run(['openclaw','automations','list','--all','--json'],
                             text=True,capture_output=True,timeout=30,check=True)
        active={j['id'] for j in json.loads(after.stdout)['jobs'] if j.get('enabled')}
        for result in results:
            if result['id'] in active:result['status']='failed'
    return results
