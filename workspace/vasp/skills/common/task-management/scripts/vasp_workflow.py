#!/usr/bin/env python3
"""JSON-in/JSON-out Skill adapter over the existing VASP workflow engine.

No model calls, OpenClaw configuration, scientific parameter changes or shell
evaluation. Run with this checkout's .venv/bin/python and a request on stdin.
"""
import contextlib
import io
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'linux'), str(ROOT / 'linux/vasp')]
from core import project, query, run, workflow, task_control
from remote import workflow_runner as runner

SOURCES = {
    'static': ('opt', None), 'chgdiff': ('opt', None),
    'dos': ('opt', None), 'band': ('static', None),
    'bader': ('chgdiff', 'combined'), 'elf': ('chgdiff', 'combined'),
    'cohp': ('opt', None),
}
OPTIONS = {
    'opt': {'no_vacuum', 'system'}, 'static': set(), 'chgdiff': set(),
    'dos': {'requests', 'energy_range', 'static_policy'}, 'band': {'energy_range'},
    'bader': {'groups'}, 'elf': set(), 'cohp': {'pairs', 'emin', 'emax'},
}
FATAL = {'missing_record', 'invalid_record', 'invalid_record_field',
         'identity_mismatch', 'unsafe_record', 'invalid_remote_path',
         'workflow_identity_mismatch'}


def canonical_run(value):
    if (not isinstance(value, str) or not run.RUN_RE.fullmatch(value)
            or int(value[4:]) < 1 or value != f'run-{int(value[4:]):03d}'):
        raise ValueError('run 必须明确为 run-001 格式')
    return value


def safe_tree(folder):
    folder = Path(folder)
    if folder.resolve() != folder:
        raise ValueError('目录不能通过软链接重定向')
    if folder.exists() and any(p.is_symlink() for p in folder.rglob('*')):
        raise ValueError('目标项目包含软链接，先核对来源与目录')


def identity(project_id, stage, rid, component=None, refresh=False):
    canonical_run(rid)
    info = query.get_run(project_id, stage, rid, component, refresh)
    if any(w['code'] in FATAL for w in info['warnings']):
        raise ValueError('项目/run 记录或远端目录不可信，请先检查查询 warnings')
    safe_tree(Path(info['paths']['local']))
    metadata = run.read_manifest(Path(info['paths']['local']))
    if (metadata.get('project_id') != project_id or metadata.get('run_id') != rid
            or metadata.get('stage') not in (stage, run.STAGE_DIRS[stage])):
        raise ValueError('run 元数据缺少明确匹配的身份')
    return info


def bounds(value):
    if (not isinstance(value, list) or len(value) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)
            or value[0] >= value[1]):
        raise ValueError('能量范围必须为两个递增有限数，单位 eV')
    return value


def validate_start(request, refresh=False):
    pid, stage = request.get('project_id'), request.get('stage')
    if not isinstance(pid, str) or project.sanitize_project_id(pid) != pid:
        raise ValueError('必须明确项目名')
    if stage not in OPTIONS:
        raise ValueError('不支持的阶段')
    if project.WORKSPACES_ROOT.resolve() != project.WORKSPACES_ROOT:
        raise ValueError('工作区不能通过软链接重定向')
    safe_tree(project.local_project_root(pid))
    settings = request.get('options', {})
    if not isinstance(settings, dict) or set(settings) - OPTIONS[stage]:
        raise ValueError('存在未知阶段选项')
    settings = dict(settings)
    model_source = request.get('source_model')
    if pid == '00_models':
        raise ValueError('00_models 是模型区，不可作为计算项目')
    if model_source is not None and (stage != 'opt' or request.get('continue_from')):
        raise ValueError('source_model 仅用于初次 OPT；后续阶段使用明确计算 run')
    continuation = request.get('continue_from')
    if continuation and stage != 'opt':
        raise ValueError('continue_from 仅用于 OPT 末态新建续算')
    source = request.get('source')
    info = None
    if stage == 'opt' and not continuation:
        if source is not None:
            raise ValueError('初次 OPT 使用 cif，不接受 source')
        if model_source is not None:
            if request.get('cif') is not None or 'no_vacuum' in settings:
                raise ValueError('模型 OPT 保留原 POSCAR，不同时接受 cif 或真空修改选项')
            from core.model_source import verify
            info = verify(model_source)
            settings['model_source'] = info
        cif = info['cif'] if model_source is not None else request.get('cif')
        if not isinstance(cif, str) or not Path(cif).is_absolute():
            raise ValueError('必须明确源 CIF 的绝对路径')
        cif = Path(cif)
        if not cif.is_file() or not cif.stat().st_size or cif.suffix.lower() != '.cif':
            raise ValueError('源 CIF 不存在、为空或扩展名错误')
        from ase.io import read
        atoms = read(cif)
        if not len(atoms):
            raise ValueError('CIF 没有原子')
        settings['cif'] = str(cif)
        if 'no_vacuum' in settings and type(settings['no_vacuum']) is not bool:
            raise ValueError('no_vacuum 必须是布尔值')
        if 'system' in settings and (not isinstance(settings['system'], str)
                                     or '\n' in settings['system'] or '\r' in settings['system']):
            raise ValueError('system 必须是单行字符串')
    else:
        if request.get('cif') is not None:
            raise ValueError('已有来源流程不接受 cif')
        if continuation:
            if source is not None or settings:
                raise ValueError('续算只接受 continue_from，继承原输入，不另加选项')
            source = dict(stage='opt', run_id=canonical_run(continuation))
            expected = ('opt', None)
        else:
            expected = SOURCES[stage]
        if (not isinstance(source, dict) or set(source) - {'stage', 'component', 'run_id'}
                or (source.get('stage'), source.get('component')) != expected):
            raise ValueError(f'必须明确同项目来源 stage={expected[0]}, component={expected[1]} 和 run_id')
        info = identity(pid, expected[0], source.get('run_id'), expected[1], refresh)
        if refresh:
            calc = info['calculation']
            required = 'unconverged' if continuation else 'completed'
            if (info['refresh_status'] != 'completed' or calc['status'] != required
                    or not calc.get('normal_end') or calc.get('converged') is not (not bool(continuation))):
                raise ValueError('来源未实时核实为所需状态；不准备、不自动重算')
        if continuation:
            settings['continue_from'] = continuation
        else:
            settings['opt_run' if stage in ('cohp','dos') else 'source_run'] = source['run_id']
    if stage == 'opt' and (project.WORKSPACES_ROOT / pid).exists():
        data = project.load(pid)
        if data.get('project_id') != pid:
            raise ValueError('已有项目身份不一致')
        if not continuation:
            from collections import Counter
            counts = dict(Counter(atoms.get_chemical_symbols()))
            if data.get('element_counts') is not None and data['element_counts'] != counts:
                raise ValueError('源 CIF 元素组成与既有项目不一致，不自动切换项目')
    if 'energy_range' in settings:
        settings['plot_options'] = {'energy_range': bounds(settings.pop('energy_range'))}
    if stage == 'dos':
        from postprocess.operations import _selection_requests
        # DOS inherits the explicit Static POSCAR; validate before allocating a run.
        settings['requests'] = _selection_requests(Path(info['paths']['local']), settings.get('requests'))
        policy=settings.get('static_policy','reuse_or_create')
        if policy not in ('reuse_or_create','force_new'):
            raise ValueError('static_policy 只能是 reuse_or_create 或 force_new')
        settings['static_policy']=policy
    if stage in ('bader', 'cohp'):
        from ase.io import read
        structure = Path(info['paths']['local']) / ('output/CONTCAR' if stage == 'cohp' else 'input/POSCAR')
        if not structure.is_file():
            raise ValueError('来源结构缺失，不能校验原子选择：' + str(structure))
        atoms = read(structure, format='vasp')
        if stage == 'bader':
            groups = settings.get('groups')
            if groups is not None:
                if not isinstance(groups, list) or not groups:
                    raise ValueError('groups 必须为非空列表或 null')
                from postprocess.analysis.bader_analysis import select_group
                for group in groups:
                    if not isinstance(group, dict) or not isinstance(group.get('name'), str) or not group['name']:
                        raise ValueError('每个 Bader 分组必须有 name')
                    select_group(atoms, group)
        else:
            from core.cohp import validate_pairs, lobsterin_text
            pairs = settings.get('pairs')
            if not isinstance(pairs, str):
                raise ValueError('COHP 必须明确 pairs，例如 73-51,73-41')
            validate_pairs(pairs, len(atoms))
            emin, emax = bounds([settings.get('emin', -5), settings.get('emax', 5)])
            lobsterin_text([[1, 2]], emin, emax)
            settings.update(emin=emin, emax=emax)
    return pid, stage, settings, info


def start_pinned_bader(pid, settings):
    """Use the existing Bader actions while bypassing legacy latest-source selection."""
    rid = runner.next_id(pid, 'bader')
    _, folder = run.create_run(project.local_project_root(pid), 'bader', rid)
    source = settings['source_run']
    run.write_manifest(folder, dict(project_id=pid, stage='bader', run_id=rid,
                                   status='workflow_prepared', source_chgdiff_run=source,
                                   dependencies=['04_chgdiff/combined/' + source]))
    workflow.create(folder, pid, 'bader', settings)
    runner.launch(folder)
    return folder


def dispatch(request):
    if isinstance(request,dict) and request.get('action') in ('query','status'):
        from core import query_response
        request=dict(request)
        detail=request.pop('detail',False);limit=request.pop('limit',20);offset=request.pop('offset',0)
        query_response.options(detail,limit,offset)
        result=_dispatch(request)
        kind='run' if request['action']=='status' else request.get('kind')
        return query_response.present(kind,result,detail,limit,offset)
    return _dispatch(request)


def _dispatch(request):
    if not isinstance(request, dict):
        raise ValueError('请求必须为 JSON 对象')
    action = request.get('action')
    allowed = {
        'capabilities': {'action'},
        'plan': {'action', 'project_id', 'stage', 'source', 'source_model', 'cif', 'continue_from', 'options'},
        'start': {'action', 'project_id', 'stage', 'source', 'source_model', 'cif', 'continue_from', 'options', 'repeat_token', 'session_key'},
        'resolve_model': {'action', 'name', 'structure_id', 'run_id'},
        'stop_all': {'action', 'project_id'},
        'monitor': {'action','project_id','stage','run_id','component','session_key','interval_seconds'},
        'status': {'action', 'project_id', 'stage', 'run_id', 'component', 'refresh_remote'},
        'resume': {'action', 'project_id', 'stage', 'run_id', 'component'},
        'cancel': {'action', 'project_id', 'stage', 'run_id', 'component'},
        'delete': {'action', 'project_id', 'stage', 'run_id', 'component', 'mode',
                   'confirm', 'force_results', 'stop_first', 'dry_run', 'archive_id'},
        'analysis': {'action', 'operation', 'project_id', 'stage', 'run_id', 'component', 'options'},
        'query': {'action', 'kind', 'project_id', 'stage', 'run_id', 'component', 'refresh_remote'},
    }
    feishu_actions = {
        'feishu_propose': {'action', 'session_key', 'request'},
        'feishu_confirm': {'action', 'session_key', 'confirmation_id'},
        'feishu_watch': {'action', 'session_key', 'project_id', 'stage', 'run_id', 'component', 'interval_seconds'},
        'feishu_check_attachment': {'action', 'session_key', 'path', 'import_source', 'project_id'},
        'feishu_sync_ledger': {'action', 'session_key', 'project_id', 'stage', 'run_id', 'component'},
        'feishu_compare': {'action', 'session_key', 'targets'},
        'feishu_send_result': {'action', 'session_key', 'project_id', 'stage', 'run_id', 'component', 'path'},
    }
    if action in feishu_actions:
        if set(request) - feishu_actions[action]:
            raise ValueError('未知飞书请求字段')
        if action == 'feishu_sync_ledger':
            from remote.feishu_workflow import owner_session
            from remote.feishu_ledger import sync
            owner_session(request['session_key'])
            identity(request['project_id'], request['stage'], request['run_id'], request.get('component'))
            return sync(request)
        if action in ('feishu_check_attachment', 'feishu_compare'):
            from core import feishu_inputs
            return (feishu_inputs.check_attachment(request) if action == 'feishu_check_attachment'
                    else feishu_inputs.compare(request))
        from remote import feishu_workflow as feishu
        if action == 'feishu_propose': return feishu.propose(request, dispatch)
        if action == 'feishu_confirm': return feishu.confirm(request, dispatch)
        if action == 'feishu_watch': return feishu.watch(request)
        return feishu.send_result(request)
    if action not in allowed or set(request) - allowed[action]:
        raise ValueError('未知 action 或请求字段')
    if action == 'resolve_model':
        from core.model_source import resolve
        return resolve(request.get('name'), request.get('structure_id'), request.get('run_id'))
    if action == 'capabilities':
        return dict(status='completed', stages=list(OPTIONS), actions=list(allowed)+list(feishu_actions),
                    options={s: sorted(v) for s, v in OPTIONS.items()},
                    calculation_mcp=False, plan_is_local_only=True,
                    starts_create_new_runs=True, changes_scientific_parameters=False)
    if action == 'stop_all':
        from remote.workflow_control import stop_project
        return stop_project(request.get('project_id'))
    if action == 'monitor':
        identity(request.get('project_id'),request.get('stage'),request.get('run_id'),request.get('component'))
        from remote.card_monitor import launch
        return launch(request['project_id'],request['run_id'],request.get('session_key'),
                      interval_seconds=request.get('interval_seconds',60),stage=request['stage'],component=request.get('component'))
    if action in ('plan', 'start'):
        if action == 'start':
            from remote.feishu_workflow import needs_confirmation
            if needs_confirmation(request):
                raise ValueError('飞书提交必须先 feishu_propose，收到本人明确确认编号后 feishu_confirm')
            task_control.require_enabled(request.get('project_id'))
        pid, stage, settings, source = validate_start(request, refresh=action == 'start')
        if action == 'plan':
            return dict(status='planned', project_id=pid, stage=stage, options=settings,
                        source=source, remote_verified=False, run_allocated=False,
                        warnings=['仅本地检查；开始时才核对远端。准备可能联机写入；DOS 会自动执行必要的 Static→DOS 链，其他阶段不自动补算缺失上游。'])
        task_control.require_enabled(pid)
        token=request.get('repeat_token')
        if token is not None and (not isinstance(token,str) or not token.strip() or len(token)>128):
            raise ValueError('repeat_token 应是用户明确要求重算时使用的固定标识，1–128 字符')
        from server_sync import load_config
        load_config()  # Fail before preparing a new OPT project when credentials are absent.
        if stage == 'bader':
            folder=task_control.start_once(pid,stage,settings,lambda:start_pinned_bader(pid,settings),token)
        elif stage == 'dos':
            dos_options={k:v for k,v in settings.items() if k!='opt_run'}
            folder=runner.start_dos_chain(pid,settings['opt_run'],dos_options,
                                          **({'repeat_token':token} if token else {}))
        else:
            folder=runner.start(pid,stage,settings,**({'repeat_token':token} if token else {}))
        monitor=None
        if request.get('session_key') and ':feishu:' not in request['session_key']:
            from remote.card_monitor import launch
            try:monitor=launch(pid,folder.name,request['session_key'],stage=('static' if stage=='dos' and run.read_manifest(folder).get('stage') in ('static','02_static') else stage),component='combined' if stage=='chgdiff' else '01_singlepoint' if stage=='cohp' else None)
            except Exception as exc:monitor=dict(status='failed',error=str(exc))
        metadata=run.read_manifest(folder)
        actual_stage=('dos' if stage=='dos' and metadata.get('stage') in ('dos','05_dos')
                      else 'static' if stage=='dos' else stage)
        chain=(dict(kind='static-to-dos',requested_stage='dos',
                    static_run=metadata.get('chain_static_run') or folder.name,
                    dos_run=folder.name if actual_stage=='dos' else None,
                    next_stage=None if actual_stage=='dos' else 'dos',
                    static_reused=bool(metadata.get('static_reused')),
                    status='dos_started' if actual_stage=='dos' else 'static_started')
               if stage=='dos' else None)
        return dict(status='started', target=dict(project_id=pid, stage=actual_stage, run_id=folder.name,
                    component='combined' if stage == 'chgdiff' else '01_singlepoint' if stage == 'cohp' else None),
                    workflow=workflow.read(folder), paths=dict(local=str(folder)), monitor=monitor,chain=chain,
                    warnings=['后台启动回执不表示计算或后处理完成；Job ID 可能稍后才生成。'])
    if action == 'query':
        kind = request.get('kind')
        if kind == 'projects':
            if set(request) != {'action', 'kind'}:
                raise ValueError('projects 不接受目标参数')
            return query.list_projects()
        if kind == 'queue':
            if set(request) != {'action', 'kind'}:
                raise ValueError('queue 不接受目标参数')
            return query.get_queue()
        if kind == 'runs':
            if set(request) - {'action', 'kind', 'project_id', 'stage', 'component'}:
                raise ValueError('runs 不接受 run_id/refresh_remote')
            return query.list_runs(request.get('project_id'), request.get('stage'), request.get('component'))
        if kind == 'results':
            if 'refresh_remote' in request:
                raise ValueError('results 不接受 refresh_remote；实时状态请用 status')
            return query.list_results(request.get('project_id'), request.get('stage'),
                                      request.get('run_id'), request.get('component'))
        raise ValueError('kind 使用 projects/runs/results/queue；单个 run 使用 status')
    if action == 'analysis':
        from postprocess.operations import execute
        options = request.get('options', {})
        if not isinstance(options, dict):
            raise ValueError('options 必须为对象')
        return execute(request.get('operation'), request.get('project_id'), request.get('stage'),
                       request.get('run_id'), request.get('component'), **options)
    if action == 'delete':
        from remote import cleanup
        mode = request.get('mode', 'archive')
        if mode not in ('archive', 'purge'):
            raise ValueError('mode 必须是 archive 或 purge')
        for flag in ('force_results', 'stop_first', 'dry_run'):
            if flag in request and type(request[flag]) is not bool:
                raise ValueError(flag + ' 必须是布尔值')
        if mode == 'archive':
            if not request.get('project_id') or not request.get('stage') or not request.get('run_id'):
                raise ValueError('归档必须明确 project_id、stage 和 run_id')
            if request.get('archive_id'):
                raise ValueError('archive_id 只用于清除归档')
        elif not request.get('archive_id'):
            raise ValueError('清除必须明确 archive_id')
        return cleanup.delete_run(
            request.get('project_id'), stage=request.get('stage'), run_id=request.get('run_id'),
            component=request.get('component'), mode=mode, confirm=request.get('confirm'),
            force_results=bool(request.get('force_results', False)),
            stop_first=bool(request.get('stop_first', False)),
            dry_run=bool(request.get('dry_run', False)), archive_id=request.get('archive_id'))
    info = identity(request.get('project_id'), request.get('stage'), request.get('run_id'),
                    request.get('component'), request.get('refresh_remote', False))
    if action == 'status':
        folder = Path(info['paths']['local'])
        if workflow.path(folder).is_file():
            state = workflow.read(folder)
            info['workflow_runtime'] = dict(worker_alive=workflow.alive(state),
                                            state_path=str(workflow.path(folder)))
            progress = run.log_dir(folder) / 'pipeline/progress.json'
            if progress.is_file():
                if progress.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError('COHP progress 超过 4 MiB，不自动读取')
                info['pipeline'] = json.loads(progress.read_text())
        return info
    stage = info['stage']
    expected_component = 'combined' if stage == 'chgdiff' else '01_singlepoint' if stage == 'cohp' else None
    if info['component'] != expected_component:
        raise ValueError('操作整个流程：CHGDIFF 指定 combined，COHP 指定 01_singlepoint')
    folder = Path(info['paths']['local'])
    if not workflow.path(folder).is_file():
        raise ValueError('该 run 没有 workflow 记录，不能自动恢复或取消')
    state = workflow.read(folder)
    if (state.get('project_id'), state.get('stage'), state.get('run_id')) != (info['project'], stage, info['run']):
        raise ValueError('workflow 身份不匹配')
    if state.get('status') == 'completed':
        return dict(status='already_completed', target=info, workflow=state)
    if action == 'resume':
        # Old workflows may have implicit sources; do not resume without pinned identity.
        options = state.get('options', {})
        if stage != 'opt' and not options.get('opt_run' if stage == 'cohp' else 'source_run'):
            raise ValueError('原流程缺少固定来源，不自动恢复')
        result = runner.launch(folder)
        return dict(status='resumed', target=info, workflow=result)
    from remote.workflow_control import stop_and_cancel
    result = stop_and_cancel(folder)
    return dict(status='failed' if any(j.get('status')=='failed' for j in result) else 'cancelled', target=info, jobs=result, files_preserved=True)


def main():
    console = io.StringIO()
    request = None
    try:
        raw = sys.stdin.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError('请求超过 1 MiB')
        request = json.loads(raw, parse_constant=lambda x: (_ for _ in ()).throw(ValueError('非法数字 ' + x)))
        with contextlib.redirect_stdout(console), contextlib.redirect_stderr(console):
            result = dispatch(request)
        failed = isinstance(result, dict) and (result.get('status') in ('failed', 'unknown', 'blocked', 'partial')
                  or result.get('refresh_status') in ('failed', 'unavailable'))
        print(json.dumps(result, ensure_ascii=False, default=str, allow_nan=False))
        return 1 if failed else 0
    except (Exception, SystemExit) as exc:
        # A failure can follow a partial preparation or launch. Never retry a write blindly.
        print(json.dumps(dict(status='failed', error=dict(type=type(exc).__name__, message=str(exc)),
                              action=request.get('action') if isinstance(request, dict) else None,
                              warnings=['若请求为写操作，先查询新 run、workflow 和提交回执；不要自动重复 start。']),
                         ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
