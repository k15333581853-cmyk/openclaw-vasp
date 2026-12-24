"""Detached stage workflows with pinned inputs and resumable checkpoints."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux/vasp'),str(ROOT/'linux')]
from core import project,run,workflow,task_control
from remote import workflow_jobs as jobs


def folder_for(project_id,stage,rid):
    root=project.local_project_root(project_id)
    if stage=='chgdiff':return root/'04_chgdiff/combined'/rid
    if stage=='cohp':return root/'08_cohp/01_singlepoint'/rid
    return run.run_path(root,stage,rid)


def next_id(project_id,stage):
    root=project.local_project_root(project_id);data=project.load(project_id)
    relative='04_chgdiff/combined' if stage=='chgdiff' else run.STAGE_DIRS[stage]
    local=[p.name for p in (root/relative).glob('run-*') if run.RUN_RE.fullmatch(p.name)]
    script=f'''
from pathlib import Path
import json,re
p=Path({data['remote_root']!r})/{relative!r}
print('__WORKFLOW__'+json.dumps([x.name for x in p.glob('run-*') if re.fullmatch('run-[0-9]+',x.name)]))
'''
    remote=jobs.remote_call(script)
    return f"run-{max([int(n[4:]) for n in local+remote]+[0])+1:03d}"



def completed_source(project_id,stage,requested=None):
    root=project.local_project_root(project_id);data=project.load(project_id)
    candidates=[requested] if requested else list(reversed(run.list_runs(root,stage)))
    for rid in candidates:
        if not run.RUN_RE.fullmatch(rid):raise ValueError('源 run 编号无效')
        folder=run.run_path(root,stage,rid)
        required=[folder/'input/POTCAR',folder/'input/runvasp.pbs']
        required += [folder/'output/CONTCAR',folder/'output/OUTCAR'] if stage=='opt' else [folder/'input/POSCAR',folder/'input/INCAR']
        if not all(p.is_file() and p.stat().st_size for p in required):continue
        status=jobs.inspect(data['remote_root']+'/'+run.STAGE_DIRS[stage]+'/'+rid,stage)
        if status['normal_end'] and status['converged'] and not status['active']:
            print('固定上游来源：'+run.STAGE_DIRS[stage]+'/'+rid)
            return rid
    raise ValueError('没有已正常收敛且本地输入/结果齐全的来源 run')


def dos_compatible_static(project_id,opt_run,rid):
    """Verify local provenance/inputs needed before a completed Static is reused."""
    root=project.local_project_root(project_id)
    folder=run.run_path(root,'static',rid)
    metadata=run.read_manifest(folder)
    if metadata.get('status')!='completed' or metadata.get('source_opt_run')!=opt_run:
        return False
    opt_structure=run.run_path(root,'opt',opt_run)/'output/CONTCAR'
    static_structure=folder/'input/POSCAR'
    chgcar=folder/'output/CHGCAR'
    if not all(p.is_file() and p.stat().st_size for p in (opt_structure,static_structure,chgcar)):
        return False
    if run.sha256(opt_structure)!=run.sha256(static_structure):
        return False
    from core.incar import parse
    values=parse(folder/'input/INCAR')
    truth=lambda value: str(value).split()[0].upper() in ('T','TRUE','.T.','.TRUE.')
    try:lmaxmix=int(values.get('LMAXMIX','0').split()[0])
    except (ValueError,IndexError):return False
    if values.get('ISPIN','1').split()[0]!='2' or lmaxmix<4 or not truth(values.get('LCHARG','')):
        return False
    recorded=metadata.get('input_files',{})
    for name in ('POSCAR','INCAR','POTCAR','KPOINTS','runvasp.pbs'):
        path=folder/'input'/name
        item=recorded.get(name,{}) if isinstance(recorded,dict) else {}
        if not path.is_file() or not path.stat().st_size or item.get('sha256')!=run.sha256(path):
            return False
    return True

def prepare(project_id,stage,options):
    """Prepare once in foreground, then pin the exact generated run for the worker."""
    if stage=='opt' and options.get('continue_from'):
        from stages.opt_continue import prepare as prepare_continuation
        return prepare_continuation(project_id,options['continue_from'],next_id(project_id,stage))['run_id']
    if stage=='cohp':
        from stages.cohp import prepare as prepare_first
        from core.cohp import validate_pairs,lobsterin_text
        validate_pairs(options['pairs'],10**9);lobsterin_text([[1,2]],options['emin'],options['emax'])
        manifest=prepare_first(project_id,options.get('opt_run'))
        from ase.io import read
        validate_pairs(options['pairs'],len(read(run.input_dir(folder_for(project_id,stage,manifest['run_id']))/'POSCAR',format='vasp')))
        return manifest['run_id']
    if stage=='elf':
        from stages.elf import prepare as prepare_elf
        return prepare_elf(project_id,options.get('source_run'))['run_id']
    if stage=='opt' and options.get('model_source'):
        from core.model_source import verify
        selected = options['model_source']
        current = verify({k:selected[k] for k in ('structure_id','poscar_sha256')})
        if current != selected:
            raise ValueError('模型来源发生变化，请重新生成计划')
    if stage=='opt':
        cif=Path(options['cif']).expanduser().resolve()
        if not cif.is_file():raise FileNotFoundError(cif)
        created,_=project.ensure_project(project_id,source_cif=cif)
        if created.name!=project_id:raise ValueError('结构属于另一个项目，请明确正确项目后再准备')
    rid=next_id(project_id,stage)
    if stage in ('band','static','dos'):
        if stage=='band':
            from stages.band import prepare as stage_prepare
            result=stage_prepare(project_id,options.get('source_run'),rid)
        else:
            import importlib
            source=completed_source(project_id,'opt' if stage=='static' else 'static',options.get('source_run'))
            options['source_run']=source
            key='opt_run' if stage=='static' else 'source_run'
            result=importlib.import_module('stages.'+stage).prepare(project_id,run_id=rid,**{key:source})
        return result['run_id']
    if stage=='chgdiff':
        from stages.chgdiff import prepare as prepare_diff
        source=completed_source(project_id,'opt',options.get('source_run'));options['source_run']=source
        prepare_diff(project_id,run_id=rid,standard=True,opt_run=source)
        from cli.chgdiff import step_validate
        if not step_validate(project_id,rid):raise ValueError('三体系输入一致性检查失败，未提交')
        return rid
    if stage=='bader':
        from cli.bader import find_latest_chgdiff_run
        source,remote=find_latest_chgdiff_run(project_id)
        options['source_run']=source;options['source_remote']=remote
        folder=folder_for(project_id,stage,rid)
        folder.mkdir(parents=True,exist_ok=False)
        run.write_manifest(folder,dict(project_id=project_id,stage=stage,run_id=rid,status='workflow_prepared',source_chgdiff_run=source))
        return rid
    if stage=='opt':
        args=[sys.executable,str(ROOT/'linux/vasp/stages/opt.py'),options['cif'],'--project',project_id,'--run',rid,'--no-interactive']
        if options.get('model_source'):
            selected=options['model_source']
            args.extend(['--model-poscar',selected['poscar'],'--model-poscar-sha256',selected['poscar_sha256']])
        if options.get('no_vacuum'):args.append('--no-vacuum')
        if options.get('fix_incar'):args.append('--yes')
        if options.get('system'):args.extend(['--system',options['system']])
        try:
            subprocess.run(args,check=True,cwd=ROOT)
        finally:
            if options.get('model_source'):
                folder=folder_for(project_id,stage,rid)
                # Keep provenance even when input preparation (e.g. POTCAR) fails.
                if run.manifest_path(folder).is_file():
                    metadata=run.read_manifest(folder)
                    metadata['source_model']=options['model_source']
                    run.write_manifest(folder,metadata)
        if options.get('model_source'):
            if run.sha256(folder/'input/POSCAR') != options['model_source']['poscar_sha256']:
                raise ValueError('计算 POSCAR 与模型来源不一致，不启动')
        return rid
    raise ValueError('未知阶段')


def launch(folder):
    folder=Path(folder)
    with workflow.lock(folder):
        state=workflow.read(folder)
        task_control.require_run_enabled(folder)
        if state['status']=='cancelled':raise ValueError('该流程已取消，重新计算请新建 run')
        if state['status']=='completed':print('该流程已完成，可选择重绘/重新分析');return state
        if state['status'] in ('starting','running') and workflow.alive(state):
            print('后台进程仍在运行，无需重复启动');return state
        command=[sys.executable,'-u',str(Path(__file__).resolve()),str(folder.resolve())]
        log=run.log_dir(folder)/'workflow/worker.log';log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('ab') as stream:
            process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,cwd=ROOT)
        state.update(status='starting',pid=process.pid,process_token=workflow.process_token(process.pid));workflow.save(folder,state)
        print(f'后台流程已启动：{state["stage"]}/{state["run_id"]}，PID {process.pid}。退出菜单不中断；电脑需保持开机联网。')
        return state


def start(project_id,stage,options=None,repeat_token=None):
    options=dict(options or {})
    return task_control.start_once(project_id,stage,options,
        lambda:_start_new(project_id,stage,options),repeat_token)


def start_dos_chain(project_id,opt_run,dos_options=None,repeat_token=None):
    """Reuse one compatible Static, or create it, then start one protected DOS."""
    dos_options=dict(dos_options or {})
    static_policy=dos_options.pop('static_policy','reuse_or_create')
    if static_policy not in ('reuse_or_create','force_new'):
        raise ValueError('static_policy 只能是 reuse_or_create 或 force_new')
    request=dict(opt_run=opt_run,dos_options=dos_options,static_policy=static_policy)
    def create():
        root=project.local_project_root(project_id)
        reusable=[]
        for rid in run.list_runs(root,'static') if static_policy=='reuse_or_create' else []:
            candidate=run.run_path(root,'static',rid)
            try:
                if not dos_compatible_static(project_id,opt_run,rid):continue
                completed_source(project_id,'static',rid)
            except (OSError,ConnectionError,RuntimeError,ValueError): continue
            reusable.append(candidate)
        if len(reusable)>1:
            raise ValueError('同一 OPT 有多个可用 Static，请明确选择后再继续：'+
                             ', '.join(p.name for p in reusable))
        if reusable:
            static_folder=reusable[0]
            settings=dict(dos_options,source_run=static_folder.name)
            dos_folder=start(project_id,'dos',settings)
            run.update_manifest(static_folder,downstream_dos_run=dos_folder.name,
                                workflow_chain='static-to-dos',static_reused=True)
            run.update_manifest(dos_folder,source_opt_run=opt_run,
                                chain_static_run=static_folder.name,
                                workflow_chain='static-to-dos',static_reused=True)
            return dos_folder
        return _start_new(project_id,'static',
                          dict(source_run=opt_run,dos_chain=dos_options))
    return task_control.start_once(project_id,'dos-chain',request,create,repeat_token)


def _start_new(project_id,stage,options=None):
    if project.sanitize_project_id(project_id)!=project_id or stage not in ('opt','static','bader','chgdiff','dos','band','elf','cohp'):
        raise ValueError('无效项目或阶段')
    options=dict(options or {})
    rid=prepare(project_id,stage,options)
    folder=folder_for(project_id,stage,rid)
    workflow.create(folder,project_id,stage,options)
    launch(folder);return folder


def wait(folder,remote,stage,state):
    absent=0;failures=0
    while True:
        task_control.require_enabled(state['project_id'])
        try:
            snapshot=jobs.inspect(remote,stage);failures=0
        except (OSError,ConnectionError,RuntimeError) as exc:
            failures+=1;state['monitor_error']=str(exc);workflow.save(folder,state)
            if failures>=10:raise
            time.sleep(30);continue
        state['remote_snapshot']=snapshot;workflow.save(folder,state)
        if snapshot['fatal']:raise RuntimeError('计算报告致命错误，必须检查输入；重新计算请新建 run')
        if not snapshot['active']:
            if snapshot['normal_end']:
                if not snapshot['converged']:raise RuntimeError('计算已退出但未达到收敛，禁止自动推进')
                return snapshot
            absent+=1
            if absent>=4:raise RuntimeError('任务不在队列且未正常结束，保留结果；重新计算需新建 run')
        else:absent=0
        time.sleep(30)


def success_plot(result):
    if result.get('status')!='completed':raise RuntimeError(result.get('error','出图失败，数据已保留'))
    return result


def actions(folder):
    state=workflow.read(folder);stage=state['stage'];pid=state['project_id'];rid=state['run_id'];options=state['options']
    m=run.read_manifest(folder);data=project.load(pid)
    if stage=='elf':
        from postprocess.service import plot_result
        return [('render',lambda s:success_plot(plot_result(pid,'elf',rid,options={k:v for k,v in options.items() if k in ('width','height')})))]
    if stage=='bader':
        from postprocess.extractors.bader import extract
        from postprocess.analysis.bader_analysis import analyze_run
        def analysis(s):
            result=analyze_run(folder,options.get('groups'))
            run.update_manifest(folder,status='completed',timestamps={'completed_at':run.now()})
            return result
        return [('bader',lambda s:extract(pid,rid,options['source_run'],managed=True,auto_analyze=False)),
                ('analysis',analysis)]
    if stage=='cohp':
        def cohp_pipeline(s):
            import fcntl
            progress=run.log_dir(folder)/'pipeline/progress.json'
            old_lock=run.log_dir(folder)/'pipeline/process.lock'
            while old_lock.exists():
                with old_lock.open('a') as stream:
                    try:
                        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
                        fcntl.flock(stream,fcntl.LOCK_UN)
                        break
                    except BlockingIOError:
                        if progress.is_file():
                            s['cohp_progress']=json.loads(progress.read_text());workflow.save(folder,s)
                time.sleep(30)
            if progress.is_file() and json.loads(progress.read_text()).get('stage')=='completed':
                return {'pipeline':'completed','recovered':True}
            command=[sys.executable,str(Path(__file__).with_name('cohp_pipeline.py')),pid,'--first-run',rid,'--pairs',options['pairs'],'--emin',str(options['emin']),'--emax',str(options['emax'])]
            subprocess.run(command,check=True,cwd=ROOT)
            return {'pipeline':'completed'}
        return [('cohp_pipeline',cohp_pipeline)]
    if stage=='chgdiff':
        from postprocess.extractors.chgdiff import resolve_sources,extract
        sources=resolve_sources(pid,rid,data,m)
        def check_diff_source(s):
            for dependency in m.get('dependencies',[]):
                snap=jobs.inspect(data['remote_root']+'/'+dependency,'opt')
                if snap['active'] or not snap['normal_end'] or not snap['converged']:raise ValueError('差分优化来源未收敛')
            return {'dependencies':m.get('dependencies',[])}
        steps=[('validate_source',check_diff_source)]
        for comp in ('combined','substrate','adsorbate'):
            component_folder=folder.parent.parent/comp/rid
            steps.append(('submit_'+comp,lambda s,f=component_folder,r=sources[comp]:jobs.submit(f,r)))
        for comp in ('combined','substrate','adsorbate'):
            steps.append(('wait_'+comp,lambda s,r=sources[comp]:wait(folder,r,'chgdiff',s)))
        def extract_diff(s):
            if not extract(pid,rid):raise RuntimeError('差分提取或出图失败')
            return {'status':'completed'}
        steps.append(('extract_and_plot',extract_diff))
        return steps
    remote=m.get('remote_directory') or m.get('remote_planned')
    copies={}
    if stage=='dos':
        source=m.get('source_static_run')
        if not source:raise ValueError('DOS 缺少固定静态来源')
        copies={'CHGCAR':data['remote_root']+'/02_static/'+source+'/CHGCAR'}
    def validate_source(s):
        for dependency in m.get('dependencies',[]):
            if dependency.startswith('01_opt/'):
                source_remote=data['remote_root']+'/'+dependency
                if stage=='opt' and m.get('continuation'):
                    from stages.opt_continue import validate_source as validate_continuation
                    validate_continuation(source_remote)
                    continue
                snapshot=jobs.inspect(source_remote,'opt')
                if snapshot['active'] or not snapshot['normal_end'] or not snapshot['converged']:
                    raise ValueError('指定优化来源尚未正常收敛：'+dependency)
        return {'dependencies':m.get('dependencies',[])}
    steps=[('validate_source',validate_source),('submit',lambda s:jobs.submit(folder,remote,copies=copies)),('wait',lambda s:wait(folder,remote,stage,s))]
    if stage in ('opt','static'):
        names=['OUTCAR','CONTCAR']+(['CHGCAR'] if stage=='static' else [])
        def collect(s):
            result=jobs.collect(folder,remote,names)
            run.update_manifest(folder,status='completed',timestamps={'completed_at':run.now()})
            return result
        steps.append(('archive',collect))
        if stage=='static' and isinstance(options.get('dos_chain'),dict):
            def start_dos(s):
                task_control.require_run_enabled(folder)
                dos_options=dict(options['dos_chain'])
                dos_options['source_run']=rid
                dos_folder=start(pid,'dos',dos_options)
                run.update_manifest(folder,downstream_dos_run=dos_folder.name,
                                    workflow_chain='static-to-dos')
                run.update_manifest(dos_folder,source_opt_run=options['source_run'],
                                    chain_static_run=rid,workflow_chain='static-to-dos')
                return {'stage':'dos','run_id':dos_folder.name,
                        'source_static_run':rid,'folder':str(dos_folder)}
            steps.append(('start_dos',start_dos))
    elif stage=='band':
        from postprocess.extractors.band import extract
        from postprocess.service import plot_result
        def extract_band(s):
            exports=run.read_manifest(folder).get('band_exports',[])
            # A receipt tied to this workflow prevents a second export after interruption.
            record=run.log_dir(folder)/'workflow/export.json'
            if record.exists():return __import__('json').loads(record.read_text())
            result=extract(pid,rid,auto_plot=False)
            workflow.atomic_json(record,result);return result
        steps.append(('extract',extract_band))
        steps.append(('plot',lambda s:success_plot(plot_result(pid,'band',rid,s['steps']['extract']['result']['name'],options=options.get('plot_options')))))
    elif stage=='dos':
        from postprocess.extractors.dos import extract
        def extract_dos(s):
            if not extract(pid,rid,options['requests'],resume=True,plot_options=options.get('plot_options')):raise RuntimeError('DOS 提取或出图失败，原数据保留')
            return {'status':'completed'}
        steps.append(('extract_and_plot',extract_dos))
    return steps


def main():
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);a=p.parse_args()
    saved=workflow.read(a.folder)
    expected=folder_for(saved['project_id'],saved['stage'],saved['run_id'])
    if a.folder.resolve()!=expected.resolve():raise ValueError('流程目标与记录中的项目/run 不一致')
    # launch holds this lock until it has persisted process identity.
    for _ in range(100):
        try:
            steps=actions(a.folder)
            workflow.execute(a.folder,steps);return
        except RuntimeError as exc:
            if '正在被其他流程操作' not in str(exc):
                if not workflow.busy(a.folder):
                    state=workflow.read(a.folder);state.update(status='failed',error=str(exc));workflow.save(a.folder,state)
                raise
            time.sleep(.1)
    raise RuntimeError('启动锁超时')


if __name__=='__main__':main()
