"""Read the exact OPT target and optionally refresh its existing OpenClaw card."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'linux'), str(ROOT/'linux/vasp')]
from core import query, project, run
from core.progress_card import build_opt_card, local_time


def gateway(method, params):
    result = subprocess.run(['openclaw', 'gateway', 'call', method, '--json',
                             '--params', json.dumps(params, ensure_ascii=False)],
                            text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError('OpenClaw 卡片 RPC 失败：' + result.stderr[-1000:])
    return json.loads(result.stdout)


def refresh(project_id, run_id, session_key=None, agent_id='vasp', interval=1, publish=False, stage='opt', component=None):
    if stage != 'opt':
        return refresh_workflow(project_id,run_id,session_key,agent_id,interval,publish,stage,component)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            info = query.get_run(project_id, 'opt', run_id, refresh_remote=True)
        except Exception as exc:
            info = query.get_run(project_id, 'opt', run_id, refresh_remote=False)
            info['refresh_status']='failed'
            info['calculation'].update(verified=False,freshness='unavailable',checked_at=None)
            info.setdefault('warnings',[]).append(dict(code='refresh_failed',message=str(exc)))
    if any(w['code'] in {'missing_record','invalid_record','identity_mismatch','unsafe_record',
                          'invalid_record_field','invalid_remote_path'} for w in info.get('warnings', [])):
        raise ValueError('目标身份或路径记录不可信，不更新卡片')
    notes = None
    target = dict(sessionKey=session_key, agentId=agent_id)
    if publish:
        if not session_key:
            raise ValueError('发布卡片必须指定原聊天 session-key')
        old = gateway('progressCard.get', target).get('card') or {}
        text = old.get('markdown') or ''
        if text and (project_id not in text or run_id not in text):
            raise ValueError('原聊天卡片已切换其他目标，不覆盖')
        if '**保留的其他事项（未执行）**' in text:
            notes = text.split('**保留的其他事项（未执行）**', 1)[1].strip()
        else:
            notes = '\n'.join(s for s in text.splitlines() if s.startswith('待办（')) or None
    data = project.load(project_id)
    counts = data.get('element_counts', {})
    if counts:
        formula = ''.join(str(e) + (str(n) if n != 1 else '') for e, n in counts.items())
        info['title_suffix'] = f' ({formula}, {sum(counts.values())} 原子)'
    metadata = run.read_manifest(Path(info['paths']['local']))
    if metadata.get('status') == 'cancelled':
        info['calculation'].update(status='cancelled', verified=True, freshness='current')
        info['refresh_status']='completed'
    card = build_opt_card(info, interval, notes)
    receipt = None
    if publish:
        receipt = gateway('progressCard.put', dict(target, markdown=card['markdown'], plan=card['plan']))
    return dict(status='completed', target=dict(project=project_id, stage='opt', run=run_id),
                **card, published=publish, receipt=receipt,
                calculation=info['calculation'],
                warnings=info.get('warnings', []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--session-key')
    parser.add_argument('--agent', default='vasp')
    parser.add_argument('--interval-minutes', type=float, default=1)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    try:
        if args.interval_minutes < 0.5:
            raise ValueError('巡检间隔必须大于零')
        result = refresh(args.project, args.run, args.session_key, args.agent, args.interval_minutes, args.publish)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(dict(status='failed', error=str(exc), calculations_untouched=True), ensure_ascii=False))
        return 1




def refresh_workflow(project_id, run_id, session_key, agent_id, interval, publish,
                     stage, component):
    """Follow only recorded chain children; never submit or advance workflows."""
    import re
    from core import workflow
    anchor = project.local_project_root(project_id)/query._relative(stage,run_id,component)
    active_stage, active_component, active_run = stage, component, run_id
    state = workflow.read(anchor) or {}
    chain = None
    if stage == 'cohp':
        path = run.log_dir(anchor)/'pipeline/progress.json'
        chain = json.loads(path.read_text()) if path.exists() else {}
        for key, comp in [('cohp_run','03_cohp'),('second_run','02_singlepoint')]:
            if chain.get(key):
                active_component, active_run = comp, chain[key]
                break
    elif stage == 'static' and isinstance(state.get('options',{}).get('dos_chain'),dict):
        child = run.read_manifest(anchor).get('downstream_dos_run')
        if child: active_stage, active_component, active_run = 'dos', None, child
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        info = query.get_run(project_id,active_stage,active_run,active_component,True)
    if any(w['code'] in {'missing_record','invalid_record','identity_mismatch','unsafe_record',
                          'invalid_record_field','invalid_remote_path'} for w in info.get('warnings',[])):
        raise ValueError('目标身份或路径记录不可信，不更新卡片')
    calc=info['calculation']
    fresh=info.get('refresh_status')=='completed' and calc.get('verified') is True and calc.get('freshness')=='current'
    ws=state.get('status')
    failed=ws=='failed' or (chain or {}).get('stage')=='failed'
    done=ws=='completed' and fresh and calc.get('status')=='completed'
    status='failed' if failed else calc.get('status','unknown') if fresh else 'unknown'
    labels={'running':'运行中','queued':'排队中','completed':'计算结束，等待后处理',
            'cancelled':'已取消','failed':'流程失败，保留现场','unconverged':'计算结束但未收敛',
            'unknown':'状态未知，本次查询未取得可靠实时结果'}
    label='计算、归档及后处理已完成' if done else labels.get(status,status)
    detail=f'{active_component or active_stage}/{active_run}，Job {calc.get("job_id") or "未取得"}'
    progress=(info.get('remote_snapshot') or {}).get('progress') or {}
    if fresh and progress.get('electronic_iteration') is not None:
        detail+=f'，{progress.get("electronic_algorithm") or ""} 电子迭代 {progress["electronic_iteration"]}'
    target=dict(sessionKey=session_key,agentId=agent_id)
    old=gateway('progressCard.get',target).get('card') or {} if publish else {}
    text=old.get('markdown') or ''
    if text and (project_id not in text or run_id not in text):
        raise ValueError('原聊天卡片已切换其他目标，不覆盖')
    binding=f'<!-- vasp-card:{project_id}:{stage}:{component or ""}:{run_id} -->'
    existing=re.search(r'<!-- vasp-card:[^>]+ -->',text)
    if existing and existing.group()!=binding:raise ValueError('原聊天卡片已切换其他目标，不覆盖')
    if not text:text=f'**{project_id} — {stage.upper()}**\n'
    line=f'**当前状态**：{label}；{detail}'
    stamp=f'核实：{local_time(calc.get("checked_at"))}；自动更新间隔 {interval:g} 分钟'
    text=re.sub(r'<!-- vasp-live-start -->.*?<!-- vasp-live-end -->','',text,flags=re.S).rstrip()
    text=re.sub(r'^.*(?:\*\*当前状态\*\*|\*\*当前状态：\*\*|核实：).*$', '', text, flags=re.M).rstrip()
    if done:
        text=text.replace('COHP 进行中','COHP 已完成')
        text=re.sub(r'job\s+[\w.]+运行中\s*\(R\)','已完成',text)
        text=re.sub(r'待 01 读完 NBANDS|待 02 完成','已完成',text)
    if stage == 'cohp' and chain:
        for comp,key in [('01_singlepoint','first_run'),('02_singlepoint','second_run'),('03_cohp','cohp_run')]:
            child=chain.get(key)
            if not child: continue
            row_status=('已完成' if done or (comp!=active_component and comp<active_component) else label)
            pattern=r'(?m)^\|\s*'+re.escape(comp)+r'\s*\|[^\n]*$'
            text=re.sub(pattern,f'| {comp} | {child} | {row_status} |',text)
    # Keep original step labels and layout; only mutate status values.
    plan=[dict(x) for x in old.get('plan',old.get('steps',[]))] if isinstance(old.get('plan',old.get('steps',[])),list) else []
    if not plan:plan=[dict(step='准备并提交计算',status='completed' if calc.get('job_id') else 'pending'),dict(step='等待计算与后处理完成',status='pending')]
    for x in plan:
        if done:
            x['status']='completed'
            x['step']=re.sub(r'运行中(?:\s*\(R\))?', '已完成',x.get('step',''))
        elif x.get('status')=='in_progress' and failed:x['status']='pending'
    if not done and all(x.get('status')=='completed' for x in plan):plan[-1]['status']='pending'
    text+='\n\n<!-- vasp-live-start -->\n'+line+'\n'+stamp+'\n<!-- vasp-live-end -->'
    if binding not in text:text+='\n'+binding
    receipt=gateway('progressCard.put',dict(target,markdown=text,plan=plan)) if publish else None
    return dict(status='completed',markdown=text,plan=plan,calculation_status=status,
                calculation_complete=done,checked_at=calc.get('checked_at'),receipt=receipt)

if __name__ == '__main__':
    sys.exit(main())
