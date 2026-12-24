"""Explicit confirmation and model-free Feishu observation over existing workflows."""
import contextvars
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'linux'), str(ROOT/'linux/vasp')]
from core import project, run, workflow, task_control
from remote.feishu_delivery import Client, settings

AUTHORIZED = contextvars.ContextVar('feishu_confirmed_start', default=False)
STATE = Path.home()/'.local/state/vasp-research-agent/feishu'


def owner_session(session):
    config = settings()
    if not config.get('enabled'):
        raise ValueError('飞书功能已禁用')
    prefix = f"agent:vasp:feishu:{config.get('account', 'default')}:direct:"
    # Current OpenClaw uses direct:<peer>; retain its earlier direct:user:<peer> identity.
    expected = {prefix + config['recipient'], prefix + 'user:' + config['recipient']}
    if session not in expected:
        raise ValueError('必须使用当前已配对本人的真实飞书独立 session_key；群聊尚未授权提交')
    return config


def needs_confirmation(request):
    return ':feishu:' in str(request.get('session_key', '')) and not AUTHORIZED.get()


def propose(request, dispatch):
    session = request['session_key']
    owner_session(session)
    start = dict(request['request'])
    if start.get('action') != 'start' or 'session_key' in start:
        raise ValueError('request 必须是尚未带 session_key 的 start 请求')
    plan = dispatch({k: v for k, v in {**start, 'action': 'plan'}.items() if k != 'repeat_token'})
    start['session_key'] = session
    token = secrets.token_hex(8)
    record = dict(status='pending', expires_at=time.time()+1800, request=start, plan=plan)
    workflow.atomic_json(STATE/'confirmations'/f'{token}.json', record)
    source = plan.get('source') or start.get('source') or {'cif': start.get('cif'), 'continue_from': start.get('continue_from')}
    text = (f"**待确认计算计划 {token}**\n项目：{start['project_id']}\n阶段：{start['stage']}\n"
            f"来源：{json.dumps(source, ensure_ascii=False)}\n选项：{json.dumps(start.get('options', {}), ensure_ascii=False)}\n"
            '新建独立 run；未提交。仅完成本地检查，远端状态在提交时重新核实。\n'
            + ('DOS 会进入受保护的 Static→DOS 组合流程。\n' if start['stage']=='dos' else '')
            + f'30 分钟内回复「确认提交 {token}」才执行；不确认即不执行。')
    receipt = Client().send(text)
    return dict(status='awaiting_confirmation', confirmation_id=token, plan=plan,
                receipt=receipt, calculations_untouched=True)


def confirm(request, dispatch):
    owner_session(request['session_key'])
    token = request['confirmation_id']
    if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{16}', token):
        raise ValueError('确认编号无效')
    folder = STATE/'confirmations'
    with workflow.lock(folder, 'confirmation-'+token):
        path = folder/f'{token}.json'
        record = json.loads(path.read_text())
        if record['request']['session_key'] != request['session_key']:
            raise ValueError('确认必须来自提出计划的同一会话')
        if record['status'] == 'done':
            return dict(status='already_processed', result=record['result'])
        if record['status'] != 'pending':
            raise ValueError('提交回执未知或失败；先查现场，禁止重复确认提交')
        if time.time() > record['expires_at']:
            raise ValueError('计划已过期，请重新生成并确认')
        record['status'] = 'claimed'
        workflow.atomic_json(path, record)
        context = AUTHORIZED.set(True)
        try:
            # Same protected JSON dispatcher, including stops, sources and DOS chain.
            result = dispatch(record['request'])
        except BaseException:
            record['status'] = 'unknown'
            workflow.atomic_json(path, record)
            raise
        finally:
            AUTHORIZED.reset(context)
        record.update(status='done', result=result)
        workflow.atomic_json(path, record)
    target = result.get('target') if result.get('status') == 'started' else None
    if target:
        try:
            result['feishu_monitor'] = watch(dict(target, session_key=request['session_key']))
        except Exception as exc:
            result['feishu_monitor'] = dict(status='failed', error=str(exc), calculation_started=True)
    return result


def watch(request):
    owner_session(request['session_key'])
    from remote.card_monitor import folder_for
    folder = folder_for(request['project_id'], request['run_id'], request['stage'], request.get('component'))
    if folder.resolve() != folder:
        raise ValueError('监控目标不能使用软链接目录')
    interval = request.get('interval_seconds', 120)
    if type(interval) is not int or not 60 <= interval <= 300:
        raise ValueError('飞书只读监控间隔必须为 60–300 秒')
    path = run.log_dir(folder)/'feishu-monitor/state.json'
    with workflow.lock(folder, 'feishu-monitor-launch'):
        old = json.loads(path.read_text()) if path.exists() else {}
        if workflow.alive(old):
            return dict(status='already_monitoring', state_path=str(path))
        state = dict(project_id=request['project_id'], stage=request['stage'], run_id=request['run_id'],
                     component=request.get('component'), session_key=request['session_key'],
                     interval_seconds=interval, status='starting')
        workflow.atomic_json(path, state)
        with path.with_name('worker.log').open('ab') as output:
            child = subprocess.Popen([sys.executable, '-u', str(Path(__file__).resolve()), str(path)],
                                     stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                     start_new_session=True, cwd=project.REPO_ROOT)
        state.update(pid=child.pid, process_token=workflow.process_token(child.pid))
        workflow.atomic_json(path, state)
    return dict(status='monitoring', state_path=str(path), interval_seconds=interval)


def snapshot(config):
    from cli.progress_card import refresh
    if config['stage'] in ('bader', 'elf'):
        from remote.card_monitor import folder_for
        folder = folder_for(config['project_id'], config['run_id'], config['stage'], config.get('component'))
        state = workflow.read(folder) if workflow.path(folder).exists() else {}
        status = state.get('status', 'unknown')
        # These are local analysis workflows, not independent PBS calculations.
        return dict(calculation_status=status, calculation_complete=status == 'completed',
                    checked_at=run.now(), markdown=f"本地分析流程：{status}；核实：{run.now()}；未查询独立 PBS 任务。")
    result = refresh(config['project_id'], config['run_id'], config['session_key'],
                     interval=config['interval_seconds']/60, publish=False,
                     stage=config['stage'], component=config.get('component'))
    # A Static→DOS anchor can finish while the child's extraction/plots are running.
    if config['stage'] == 'static':
        from remote.card_monitor import folder_for
        folder = folder_for(config['project_id'], config['run_id'], 'static')
        anchor = workflow.read(folder) if workflow.path(folder).exists() else {}
        if isinstance(anchor.get('options', {}).get('dos_chain'), dict):
            child = run.read_manifest(folder).get('downstream_dos_run')
            child_state = {}
            if child:
                child_folder = folder_for(config['project_id'], child, 'dos')
                if workflow.path(child_folder).exists(): child_state = workflow.read(child_folder)
            result['calculation_complete'] = bool(result.get('calculation_complete') and child_state.get('status') == 'completed')
            if child_state.get('status') in ('failed', 'cancelled'):
                result['calculation_status'] = child_state['status']
            elif not result['calculation_complete'] and result.get('calculation_status') == 'completed':
                result['markdown'] += '\n整个 Static→DOS 链尚未完成，继续等待下游流程和后处理。'
    # Calculation end is not workflow end. OPT also requires its workflow when present.
    if config['stage'] == 'opt':
        from remote.card_monitor import folder_for
        folder = folder_for(config['project_id'], config['run_id'], 'opt')
        if workflow.path(folder).exists():
            status = workflow.read(folder).get('status')
            result['calculation_complete'] = result.get('calculation_complete') and status == 'completed'
            if status in ('failed', 'cancelled'):
                result['calculation_status'] = status
            elif not result['calculation_complete'] and result.get('calculation_status') == 'completed':
                result['markdown'] += '\n计算已结束；整个 workflow 尚未完成，继续等待归档及后处理。'
    return result


def update(config, result, client):
    status = result.get('calculation_status', 'unknown')
    complete = result.get('calculation_complete') is True
    terminal = complete or status in ('failed', 'cancelled', 'unconverged', 'stopped')
    label = '工作流完成' if complete else {'failed':'流程失败，请核对现场', 'cancelled':'已取消', 'unconverged':'计算结束但未收敛', 'stopped':'停止标记已生效，监控退出；PBS 是否已取消需核对'}.get(status,status)
    title = f"**{config['project_id']} / {config['stage']} / {config['run_id']}**"
    text = title+'\n'+result['markdown']
    # One editable progress message; new notification only at terminal transitions.
    if not config.get('message_id'):
        response = client.send(text)
        config['message_id'] = response['data']['message_id']
    elif hashlib.sha256(text.encode()).hexdigest() != config.get('content_hash'):
        client.send(text, config['message_id'])
    config['content_hash'] = hashlib.sha256(text.encode()).hexdigest()
    if terminal and not config.get('terminal_receipt'):
        config['terminal_receipt'] = client.send(title+f'\n**任务通知：{label}**\n核实时间：{result.get("checked_at") or "本地流程记录；未取得远端时间"}')
    config.update(last_status=status, checked_at=result.get('checked_at'), status='completed' if terminal else 'running', error=None)
    return terminal


def observe(path):
    from remote.card_monitor import folder_for
    path = Path(path)
    config = json.loads(path.read_text())
    folder = folder_for(config['project_id'], config['run_id'], config['stage'], config.get('component'))
    with workflow.lock(folder, 'feishu-observer'):
        config.update(pid=os.getpid(), process_token=workflow.process_token(os.getpid()))
        while True:
            try:
                if not settings().get('enabled'):
                    config['status'] = 'disabled'
                    workflow.atomic_json(path, config)
                    return
                owner_session(config['session_key'])
                result = snapshot(config)
                stopped = task_control.read(config['project_id']).get('stopped') or (folder/'.run/stop.json').exists()
                if stopped:
                    result.update(calculation_status='stopped', calculation_complete=False)
                    result['markdown'] += '\n检测到项目/任务停止标记，监控退出；不能仅凭标记断言 PBS 已取消。'
                done = update(config, result, Client())
                if settings().get('ledger', {}).get('status') == 'ready':
                    try:
                        from remote.feishu_ledger import sync
                        config['ledger_receipt'] = sync(config, result)
                        config.pop('ledger_error', None)
                    except Exception as exc:
                        # Ledger errors must never restart calculations or suppress notices.
                        config['ledger_error'] = str(exc)
                workflow.atomic_json(path, config)
                if done:
                    return
            except Exception as exc:
                # Do not report a stale snapshot as current or flood messages on errors.
                error = str(exc)
                try:
                    update(config, dict(calculation_status='unknown', calculation_complete=False,
                                        checked_at=None, markdown='本轮查询失败，状态未知；不依据旧快照报告完成。'), Client())
                except Exception:
                    pass
                config.update(error=error, last_error_at=run.now(), last_status='unknown')
                workflow.atomic_json(path, config)
            time.sleep(config['interval_seconds'])


def send_result(request):
    owner_session(request['session_key'])
    from remote.card_monitor import folder_for
    folder = folder_for(request['project_id'], request['run_id'], request['stage'], request.get('component'))
    output = (folder/'output').resolve()
    file = Path(request['path'])
    if (folder.resolve() != folder or output != folder/'output' or not file.is_absolute()
            or file.resolve() != file or not file.is_relative_to(output)):
        raise ValueError('只允许发送明确 run/output 下的结果文件')
    return dict(status='sent', path=str(file), receipt=Client().upload(file))


if __name__ == '__main__':
    # Direct worker entry never exposes start/resume/qsub.
    observe(sys.argv[1])
