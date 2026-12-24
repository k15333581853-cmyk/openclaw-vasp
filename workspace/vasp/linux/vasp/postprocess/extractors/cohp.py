"""Retrieve selected-run COHP results and invoke plotting."""
import json
from textwrap import dedent
from core import project,run,cohp
from remote.python_exec import run_python
from postprocess.analysis.cohp import parse_icohplist
from postprocess.plotters.cohp import render_results

def result_check_script(remote):
    """Build the exact remote script used before downloading completed results."""
    return dedent(f'''
    from pathlib import Path
    import json,shutil
    p=Path({remote!r});log=p/'.run/logs'/'lobster';log.mkdir(parents=True,exist_ok=True)
    t=(p/'lobsterout').read_text(errors='replace') if (p/'lobsterout').is_file() else (log/'lobsterout').read_text(errors='replace') if (log/'lobsterout').is_file() else ''
    if 'finished' not in t.lower() or 'ERROR' in t:raise RuntimeError('LOBSTER 尚未成功完成')
    for n in ['COHPCAR.lobster','ICOHPLIST.lobster']:
     if not (p/n).is_file() or not (p/n).stat().st_size:raise RuntimeError('缺少生成文件 '+n)
    for n in ['lobsterout','lobster.out']:
     if (p/n).is_file():shutil.move(str(p/n),str(log/n))
    print('__COHP_RESULTS__'+json.dumps(True))
    ''')


def extract(project_id,run_id):
    data=project.load(project_id);folder=cohp.run_path(project.local_project_root(project_id),'cohp',run_id)
    m=run.read_manifest(folder);remote=cohp.remote_path(data['remote_root'],'cohp',run_id)
    if m.get('remote_directory')!=remote:raise ValueError('COHP 远端目录不一致')
    from core.workflow import atomic_json
    receipt=run.log_dir(folder)/'cohp-postprocess.json'
    state=json.loads(receipt.read_text()) if receipt.is_file() else {}
    if not state.get('downloaded'):
        from server_sync import JumpSession,load_config
        session=JumpSession(load_config());session.open()
        try:
            script=result_check_script(remote)
            run_python(session,script,'__COHP_RESULTS__')
            for name in ['COHPCAR.lobster','ICOHPLIST.lobster']:
                target=run.output_dir(folder)/name
                partial=target.with_name(name+'.partial')
                session.download(remote+'/'+name,partial)
                if not partial.is_file() or not partial.stat().st_size:raise ValueError('COHP 结果下载不完整 '+name)
                partial.replace(target)
            for name in ['lobsterout','lobster.out','batch.out','batch.err']:session.download(remote+'/.run/logs/lobster/'+name,run.log_dir(folder)/name)
        finally:session.close()
        state['downloaded']=True
        state['data_hashes']={n:run.sha256(run.output_dir(folder)/n) for n in ['COHPCAR.lobster','ICOHPLIST.lobster']}
        atomic_json(receipt,state)
    if any(run.sha256(run.output_dir(folder)/n)!=h for n,h in state['data_hashes'].items()):raise ValueError('COHP 数据被修改，拒绝复用恢复记录')
    if not state.get('rendered'):
        state['summary']=render_results(project_id,run_id)
        state['rendered']=True;atomic_json(receipt,state)
    if not state.get('synced'):
        from remote.cohp_results import sync_results
        sync_results(project_id,run_id,state['summary'].get('files'))
        state['synced']=True;atomic_json(receipt,state)
    return state['summary']


