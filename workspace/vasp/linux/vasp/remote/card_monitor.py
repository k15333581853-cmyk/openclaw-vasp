"""Model-free, read-only workflow observation; publishes through existing card RPC."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux/vasp'),str(ROOT/'linux')]
from core import project,run,workflow,task_control,query


def folder_for(project_id,run_id,stage="opt",component=None):
    if project.sanitize_project_id(project_id)!=project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('监控必须指定明确项目与 run')
    folder=project.local_project_root(project_id)/query._relative(stage,run_id,component)
    metadata=run.read_manifest(folder)
    if metadata.get('project_id')!=project_id or metadata.get('run_id')!=run_id:
        raise ValueError('监控身份不匹配')
    return folder


def launch(project_id,run_id,session_key,agent_id='vasp',interval_seconds=60,stage='opt',component=None):
    if not session_key or not isinstance(session_key,str):raise ValueError('必须指定原聊天 session_key')
    if type(interval_seconds) is not int or not 30<=interval_seconds<=300:
        raise ValueError('只读查询周期应为 30–300 秒')
    folder=folder_for(project_id,run_id,stage,component)
    path=run.log_dir(folder)/'card-monitor/state.json'
    with workflow.lock(folder,'card-monitor-launch'):
        old=json.loads(path.read_text()) if path.exists() else {}
        if workflow.alive(old):
            if old.get('session_key')!=session_key:raise ValueError('该 run 已绑定其他聊天，拒绝覆盖')
            return dict(old,status='already_monitoring')
        metadata=run.read_manifest(folder)
        config=dict(project_id=project_id,run_id=run_id,stage=stage,component=component,session_key=session_key,agent_id=agent_id,
                    interval_seconds=interval_seconds,status='starting')
        workflow.atomic_json(path,config)
        log=path.with_name('worker.log')
        with log.open('ab') as stream:
            proc=subprocess.Popen([sys.executable,'-u',str(Path(__file__).resolve()),str(path)],
                stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,cwd=ROOT)
        config.update(pid=proc.pid,process_token=workflow.process_token(proc.pid))
        workflow.atomic_json(path,config)
        return config


def tick(config):
    from cli.progress_card import refresh
    return refresh(config['project_id'],config['run_id'],config['session_key'],config['agent_id'],
                   config['interval_seconds']/60,True,stage=config.get('stage','opt'),component=config.get('component'))


def observe(path,refresh=None,sleep=time.sleep):
    path=Path(path)
    with workflow.lock(path.parents[3],'card-monitor'):
        config=json.loads(path.read_text())
        config.update(pid=os.getpid(),process_token=workflow.process_token(os.getpid()),status='running')
        refresh=refresh or tick
        while True:
            started=time.monotonic()
            folder=folder_for(config['project_id'],config['run_id'],config.get('stage','opt'),config.get('component'))
            try:
                result=refresh(config)
                config.update(checked_at=result.get('checked_at'),last_status=result.get('calculation_status'),error=None)
                terminal=result.get('calculation_complete') or result.get('calculation_status') in ('cancelled','failed','unconverged')
                stopped=task_control.read(config['project_id']).get('stopped') or (folder/'.run/stop.json').exists()
                if terminal or stopped:
                    config.update(status='stopped' if stopped else 'completed')
                    workflow.atomic_json(path,config)
                    return config
            except Exception as exc:
                config.update(error=str(exc),last_error_at=run.now())
                if '原聊天卡片已切换' in str(exc):
                    config['status']='target_changed';workflow.atomic_json(path,config);return config
                if task_control.read(config['project_id']).get('stopped'):
                    config['status']='stopped';workflow.atomic_json(path,config);return config
            workflow.atomic_json(path,config)
            sleep(max(0,config['interval_seconds']-(time.monotonic()-started)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state',type=Path)
    observe(parser.parse_args().state)
