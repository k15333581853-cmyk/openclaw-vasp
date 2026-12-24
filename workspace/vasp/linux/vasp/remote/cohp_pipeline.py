"""Continue an explicitly selected first singlepoint through second VASP and LOBSTER."""
import argparse,fcntl,json,os,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp')]
from core import project,run,cohp
from stages.cohp import prepare_cohp,prepare_lobster
from remote.cohp_submit import submit
from remote.python_exec import run_python
from server_sync import JumpSession,load_config


def inspect(remote,job_id,lobster=False):
    script=rf'''
from pathlib import Path
import subprocess,json,re
p=Path({remote!r});job={job_id!r}
r=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=30)
if r.returncode:raise RuntimeError('PBS 查询失败，不据此认定任务已结束：'+r.stderr)
matched=[]
for block in re.split(r'(?m)^Job Id:\s*',r.stdout)[1:]:
 jid=block.splitlines()[0].strip()
 if jid.split('.')[0]==job.split('.')[0]:matched.append(block)
if len(matched)>1:raise RuntimeError('多个 PBS 编号匹配')
state=re.search(r'job_state\s*=\s*(\S+)',matched[0]) if matched else None
t=(p/'OUTCAR').read_text(errors='replace') if (p/'OUTCAR').is_file() else ''
v=(p/'vasp.out').read_text(errors='replace') if (p/'vasp.out').is_file() else ''
l=next(((p/n).read_text(errors='replace') for n in ['lobsterout','.run/logs/lobster/lobsterout'] if (p/n).is_file()),'')
steps=re.findall(r'(?:DAV|RMM|CG)[: ]+(\d+)',v)
print('__COHP_STATE__'+json.dumps({{
'queue_state':state[1] if state else None,'qstat_rc':0 if matched else 1,
'finished':('finished' in l.lower()) if {lobster!r} else ('General timing and accounting' in t[-30000:]),
'converged':True if {lobster!r} else ('aborting loop because EDIFF is reached' in t),
'error':('ERROR' in l) if {lobster!r} else any(x in v for x in ['VERY BAD NEWS','ZBRENT: fatal error','BRMIX: very serious problems']),
'last_electronic_step':steps[-1] if steps else None,'tail':l[-1500:] if {lobster!r} else v[-1200:]}}))
'''
    s=JumpSession(load_config());s.open()
    try:return run_python(s,script,'__COHP_STATE__')
    finally:s.close()


def main():
    p=argparse.ArgumentParser();p.add_argument('project_id');p.add_argument('--first-run',required=True)
    p.add_argument('--second-run');p.add_argument('--cohp-run');p.add_argument('--pairs',required=True)
    p.add_argument('--emin',type=float,default=-5);p.add_argument('--emax',type=float,default=5);a=p.parse_args()
    root=project.local_project_root(a.project_id);first=cohp.run_path(root,'singlepoint',a.first_run)
    here=run.log_dir(first)/'pipeline';here.mkdir(exist_ok=True);state_path=here/'progress.json'
    lock=(here/'process.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    def save(stage,**values):
        if stage!='failed':state.pop('error',None)
        state.update(stage=stage,pid=os.getpid(),updated_at=run.now(),**values)
        temp=state_path.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n');temp.replace(state_path)
        print(stage,values,flush=True)
    def wait(folder,kind):
        m=run.read_manifest(folder)
        if not m.get('job_id'):raise RuntimeError('选定 run 没有提交编号')
        absent=0;misses=0;deadline=time.monotonic()+7*24*3600
        while time.monotonic()<deadline:
            try:
                status=inspect(m['remote_directory'],m['job_id'],kind=='lobster');misses=0
                save(kind+'_running',current_directory=str(folder),job_id=m['job_id'],calculation=status)
                if status['error']:raise RuntimeError('计算报告错误：'+status['tail'])
                if status['finished'] and status['qstat_rc']!=0:
                    if not status['converged']:raise RuntimeError('单点结束但未达到 EDIFF')
                    return
                absent=absent+1 if status['qstat_rc']!=0 else 0
                if absent>=4:raise RuntimeError('任务已离开队列且没有正常结束标记：'+status['tail'])
            except (OSError,ConnectionError,TimeoutError) as exc:
                misses+=1;save(kind+'_connection_retry',error=str(exc))
                if misses>=10:raise
            time.sleep(45)
        raise RuntimeError('超过七天监控时限，请核对服务器状态')
    def archive_vasp(folder):
        m=run.read_manifest(folder);s=JumpSession(load_config());s.open()
        try:
            for n in ['OUTCAR','CONTCAR']:s.download(m['remote_directory']+'/'+n,run.output_dir(folder)/n)
            for n in ['vasp.out','batch.out','batch.err','OSZICAR']:
                try:s.download(m['remote_directory']+'/'+n,run.log_dir(folder)/n)
                except FileNotFoundError:pass
        finally:s.close()
        run.update_manifest(folder,status='completed',timestamps={'completed_at':run.now()})
    try:
        if state.get('stage')=='completed':return
        save('first_singlepoint',pairs=a.pairs,first_run=a.first_run,second_run=state.get('second_run') or a.second_run,cohp_run=state.get('cohp_run') or a.cohp_run)
        if not run.read_manifest(first).get('job_id'):
            submit(a.project_id,'singlepoint',a.first_run)
        wait(first,'first_singlepoint');archive_vasp(first)
        second_id=state.get('second_run') or a.second_run
        if not second_id:
            candidates=[rid for rid in cohp.list_runs(root,'second') if run.read_manifest(cohp.run_path(root,'second',rid)).get('source_singlepoint_run')==a.first_run]
            if len(candidates)>1:raise RuntimeError('多个第二次单点引用当前来源，请明确选择后恢复')
            if candidates:
                second_id=candidates[0];save('second_recovered',second_run=second_id)
        second=cohp.run_path(root,'second',second_id) if second_id else None
        if second is None or not second.exists():
            save('second_preparing')
            prepared=prepare_cohp(a.project_id,a.first_run,run_id=second_id)
            second_id=prepared['run_id'];second=cohp.run_path(root,'second',second_id)
            save('second_prepared',second_run=second_id)
        m=run.read_manifest(second)
        if m.get('source_singlepoint_run')!=a.first_run:raise RuntimeError('第二次单点来源不符')
        if not m.get('vasp_job_id'):
            save('second_submitting');submit(a.project_id,'second',second_id)
        wait(second,'second_singlepoint');archive_vasp(second)
        third_id=state.get('cohp_run') or a.cohp_run
        if not third_id:
            candidates=[rid for rid in cohp.list_runs(root,'cohp') if run.read_manifest(cohp.run_path(root,'cohp',rid)).get('source_second_run')==second_id]
            if len(candidates)>1:raise RuntimeError('多个 LOBSTER run 引用当前来源，请明确选择后恢复')
            if candidates:
                third_id=candidates[0];save('lobster_recovered',cohp_run=third_id)
        third=cohp.run_path(root,'cohp',third_id) if third_id else None
        if third is None or not third.exists():
            save('lobster_preparing')
            prepared=prepare_lobster(a.project_id,second_id,a.pairs,a.emin,a.emax,run_id=third_id)
            third_id=prepared['run_id'];third=cohp.run_path(root,'cohp',third_id)
            save('lobster_prepared',cohp_run=third_id)
        m=run.read_manifest(third)
        if m.get('source_second_run')!=second_id:raise RuntimeError('第三步来源不符')
        if not m.get('lobster_job_id'):
            save('lobster_submitting');submit(a.project_id,'cohp',third_id,lobster=True)
        wait(third,'lobster');save('extracting')
        from postprocess.extractors.cohp import extract
        summary=extract(a.project_id,third_id)
        save('completed',result_directory=str(run.output_dir(third)),summary=summary)
    except BaseException as exc:
        save('failed',error=f'{type(exc).__name__}: {exc}');raise

if __name__=='__main__':main()
