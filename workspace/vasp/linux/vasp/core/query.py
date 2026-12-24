"""Unified read-only queries for explicit project/stage/component/run identities."""
import json
from pathlib import Path, PurePosixPath
from core import project, run

SCHEMA_VERSION = 1


def get_queue():
    """Read the connected account's current PBS queue; no project/run required."""
    from remote.queue_status import observe
    return observe()

STAGES = {k: v for k, v in run.STAGE_DIRS.items() if k != 'custom'}
COMPONENTS = {'chgdiff': ('combined', 'substrate', 'adsorbate'),
              'cohp': ('01_singlepoint', '02_singlepoint', '03_cohp')}


def _warning(warnings, code, message, path=None):
    item = dict(code=code, message=message)
    if path is not None: item['path'] = str(path)
    warnings.append(item)


def _read(path, boundary, warnings, required=False):
    if not path.resolve().is_relative_to(boundary):
        _warning(warnings, 'unsafe_record', '记录路径超出所属目录，未读取', path)
        return {}
    try:
        with path.open('rb') as stream: raw = stream.read(4*1024*1024+1)
        if len(raw) > 4*1024*1024: raise ValueError('JSON 记录超过 4 MiB')
        data = json.loads(raw)
        if not isinstance(data, dict): raise ValueError('记录必须是 JSON 对象')
        return data
    except FileNotFoundError:
        if required: _warning(warnings, 'missing_record', '记录缺失', path)
    except (OSError, ValueError) as exc:
        _warning(warnings, 'invalid_record', str(exc), path)
    return {}


def _project(project_id):
    if not isinstance(project_id, str) or project.sanitize_project_id(project_id) != project_id:
        raise ValueError('必须明确指定有效项目名')
    workspace = project.WORKSPACES_ROOT.resolve()
    folder = workspace/project_id
    if folder.resolve() != folder: raise ValueError('项目目录不能通过软链接重定向')
    if not folder.is_dir(): raise FileNotFoundError('项目不存在：'+project_id)
    warnings = []; data = _read(folder/'project.json', folder, warnings, True)
    if data.get('project_id') not in (None, project_id):
        _warning(warnings, 'identity_mismatch', 'project.json 与项目目录不一致')
    return folder, data, warnings


def _stage(stage):
    if stage in STAGES: return stage
    for key, value in STAGES.items():
        if stage == value: return key
    raise ValueError('阶段必须是 opt/static/bader/chgdiff/dos/band/elf/cohp 或对应阶段目录名')


def _relative(stage, run_id, component):
    if not isinstance(run_id, str) or not run.RUN_RE.fullmatch(run_id) or int(run_id[4:]) < 1 or f'run-{int(run_id[4:]):03d}' != run_id:
        raise ValueError('必须明确指定 run-NNN，例如 run-001')
    if stage in COMPONENTS:
        if component not in COMPONENTS[stage]: raise ValueError('必须明确指定 component：'+', '.join(COMPONENTS[stage]))
    elif component is not None:
        raise ValueError('该阶段不接受 component')
    return Path(STAGES[stage])/component/run_id if component else Path(STAGES[stage])/run_id


def _timestamp(data):
    stamps = data.get('timestamps')
    values = [data.get('updated_at')]
    if isinstance(stamps, dict): values += list(stamps.values())
    return max((x for x in values if isinstance(x, str)), default=None)


def _remote_path(data, metadata, stage, run_id, component):
    base = data.get('remote_root')
    if not isinstance(base, str): raise ValueError('project.json 缺少远端项目路径')
    base = PurePosixPath(base)
    if not base.is_absolute() or '..' in base.parts: raise ValueError('远端项目路径无效')
    expected = base/PurePosixPath(_relative(stage, run_id, component).as_posix())
    recorded = metadata.get('remote_directory') or metadata.get('remote_planned')
    path = PurePosixPath(recorded) if isinstance(recorded, str) else expected
    allowed = [expected]
    if stage == 'chgdiff' and component != 'combined':
        allowed.append(base/'04_chgdiff/combined'/run_id/component)
    if path not in allowed or '..' in path.parts:
        raise ValueError('远端记录与明确选定的项目/阶段/分支/run 不一致')
    return str(path)


def _upstream(metadata, warnings):
    values = metadata.get('dependencies', [])
    if not isinstance(values, list):
        _warning(warnings, 'invalid_dependencies', 'dependencies 必须是列表'); values = []
    sources = [('source_opt_run', '01_opt'), ('source_static_run', '02_static'),
               ('source_chgdiff_run', '04_chgdiff/combined'),
               ('source_singlepoint_run', '08_cohp/01_singlepoint'),
               ('source_second_run', '08_cohp/02_singlepoint')]
    refs = [(x, 'dependencies') for x in values]
    refs += [(prefix+'/'+metadata[key], key) for key, prefix in sources
             if isinstance(metadata.get(key), str)]
    result = {}; pattern_parts = {v:k for k,v in STAGES.items()}
    for value, field in refs:
        parts = value.split('/') if isinstance(value, str) else []
        try:
            stage = pattern_parts[parts[0]]
            component = parts[1] if stage in COMPONENTS else None
            rid = parts[-1]
            if str(_relative(stage, rid, component)) != value: raise ValueError()
        except (KeyError, IndexError, ValueError):
            _warning(warnings, 'invalid_dependency', '来源格式无效，未猜测：'+str(value)); continue
        if value not in result:
            result[value] = dict(stage=stage, component=component, run=rid, reference=value, recorded_in=[field])
        elif field not in result[value]['recorded_in']: result[value]['recorded_in'].append(field)
    upstream = list(result.values())
    if isinstance(metadata.get('source_cif'), str):
        upstream.append(dict(stage='source', component=None, run=None,
                             path=metadata['source_cif'], recorded_in=['source_cif']))
    return upstream


def _cached_calculation(metadata, state, remote, warnings):
    recorded = metadata.get('status')
    accepted = {'prepared', 'queued', 'running', 'completed', 'failed', 'cancelled', 'unconverged', 'incomplete', 'held', 'waiting', 'suspended', 'exiting'}
    status = recorded if isinstance(recorded, str) and recorded in accepted else 'unknown'
    if recorded in ('ready',): status = 'prepared'
    if recorded in ('submitted', 'submitting'):
        _warning(warnings, 'historical_submission', '提交记录不代表当前仍在排队或运行；可显式刷新远端状态')
    info = dict(status=status, recorded_status=recorded, job_id=metadata.get('job_id'),
                queue_state=None, normal_end=None, converged=None, source='local_record',
                checked_at=_timestamp(metadata), freshness='historical', verified=False)
    candidates = []
    steps = state.get('steps', {})
    if isinstance(steps, dict):
        for key, step in steps.items():
            if not isinstance(step, dict): continue
            result = step.get('result')
            if key.startswith('wait') and isinstance(result, dict):
                candidates.append((result, step.get('finished_at')))
    if isinstance(metadata.get('remote_status'), dict):
        candidates.append((metadata['remote_status'], metadata['remote_status'].get('checked_at')))
    for snapshot, checked in candidates:
        if not remote or (snapshot.get('remote') or snapshot.get('remote_directory')) != remote: continue
        from remote.query_status import classify
        info.update(status=classify(snapshot, recorded), queue_state=snapshot.get('queue_state'),
                    normal_end=snapshot.get('normal_end'), converged=snapshot.get('converged'),
                    source='cached_remote', checked_at=checked, freshness='historical')
    return info


def _postprocess(folder, warnings):
    """Summarize the latest recorded analysis/plot, without returning large payloads."""
    result = {}
    for name, pattern in [('latest_plot', '.run/logs/plotting/*/result.json'),
                          ('latest_analysis', '.run/logs/analysis/analysis-*.json')]:
        paths = list(folder.glob(pattern))
        if not paths:
            result[name] = None; continue
        try:
            path = max(paths, key=lambda p: p.stat().st_mtime_ns)
            data = _read(path, folder, warnings, True)
        except OSError as exc:
            _warning(warnings, 'invalid_postprocess_record', str(exc)); result[name] = None; continue
        if data.get('source_run') not in (None, folder.name):
            _warning(warnings, 'postprocess_identity_mismatch', '后处理来源 run 与目录不一致，未使用', path)
            result[name] = None; continue
        result[name] = dict(status=data.get('status','unknown'), record=str(path),
                            checked_at=data.get('finished_at') or data.get('created_at'),
                            export_id=data.get('export_id'), error=data.get('error'),
                            source='local_record', freshness='historical')
        if data.get('status') == 'failed':
            _warning(warnings, 'postprocess_failed', '最近一次后处理失败，不等于计算失败', path)
    return result


def get_run(project_id, stage, run_id, component=None, refresh_remote=False):
    """Query one exact run. Never write files, acquire run locks or start jobs."""
    if type(refresh_remote) is not bool: raise ValueError('refresh_remote 必须为布尔值')
    stage = _stage(stage)
    base, data, warnings = _project(project_id)
    folder = base/_relative(stage, run_id, component)
    if folder.resolve() != folder: raise ValueError('run 路径不能通过软链接重定向')
    if not folder.is_dir(): raise FileNotFoundError('run 不存在：'+str(folder))
    metadata = _read(folder/'.run/run.json', folder, warnings, True)
    for key in ('project_id','run_id','stage','component','status','job_id','remote_directory','remote_planned'):
        if metadata.get(key) is not None and not isinstance(metadata[key], str):
            _warning(warnings, 'invalid_record_field', key+' 必须是字符串或 null')
            metadata[key] = None
    for key, expected in [('project_id', project_id), ('run_id', run_id), ('component', component)]:
        if metadata.get(key) not in (None, expected):
            _warning(warnings, 'identity_mismatch', key+' 与查询目标不一致')
    if metadata.get('stage') not in (None, stage, STAGES[stage]):
        _warning(warnings, 'identity_mismatch', '阶段记录与目录不一致')
    state = _read(folder/'.run/logs/workflow/state.json', folder, warnings)
    state_valid = all(state.get(k) in (None, expected) for k, expected in [('project_id',project_id), ('stage',stage), ('run_id',run_id)])
    if not state_valid:
        _warning(warnings, 'workflow_identity_mismatch', '流程记录与查询目标不一致，未使用'); state = {}
    try: remote = _remote_path(data, metadata, stage, run_id, component)
    except ValueError as exc:
        remote = None; _warning(warnings, 'invalid_remote_path', str(exc))
    identity_ok = bool(metadata) and not any(x['code'] in ('identity_mismatch', 'unsafe_record', 'invalid_record_field') for x in warnings)
    calculation = _cached_calculation(metadata, state, remote, warnings)
    calculation['kind'] = 'analysis' if stage in ('bader','elf') else 'lobster' if stage=='cohp' and component=='03_cohp' else 'vasp'
    if not identity_ok:
        calculation.update(status='unknown', normal_end=None, converged=None, queue_state=None, verified=False)
    refresh = 'not_requested'
    remote_snapshot = None
    if refresh_remote:
        if stage in ('bader','elf'):
            refresh = 'not_applicable'
            _warning(warnings, 'no_pbs_calculation', '此阶段为分析/绘图，不按独立 PBS 计算查询')
        elif not identity_ok or not remote:
            refresh = 'unavailable'; calculation.update(status='unknown')
            _warning(warnings, 'refresh_unavailable', '缺少可信的 run 身份或远端目录，未连接服务器')
        else:
            from remote.query_status import observe, classify
            try:
                remote_snapshot = observe(remote, stage, component, metadata.get('job_id'))
                calculation.update(status=classify(remote_snapshot, metadata.get('status')),
                    job_id=remote_snapshot.get('job_id'), queue_state=remote_snapshot.get('queue_state'),
                    normal_end=remote_snapshot.get('normal_end'), converged=remote_snapshot.get('converged'),
                    checked_at=remote_snapshot['checked_at'], source='remote', freshness='current', verified=True)
                refresh = 'completed'
            except Exception as exc:
                calculation.update(status='unknown', normal_end=None, converged=None, queue_state=None,
                                   checked_at=run.now(), source='remote', freshness='unavailable', verified=False)
                refresh = 'failed'; _warning(warnings, 'remote_query_failed', str(exc))
    from postprocess.inventory import scan_results
    inventory = scan_results(folder, stage, component)
    if not identity_ok:
        for action in inventory['available_actions']:
            action['blocked_reason'] = 'run 记录缺失或身份不一致，必须先核对'
    warnings += [dict(code='result_inventory', message=x) for x in inventory.pop('warnings')]
    return dict(schema_version=SCHEMA_VERSION, queried_at=run.now(), project=project_id, stage=stage,
        stage_directory=STAGES[stage], component=component, run=run_id,
        paths=dict(local=str(folder), remote=remote), calculation=calculation,
        workflow=dict(status=state.get('status','unknown'), current_step=state.get('current_step'),
                      checked_at=state.get('updated_at'), source='local_record',
                      freshness='historical', error=state.get('error')),
        postprocess=_postprocess(folder, warnings),
        upstream=_upstream(metadata, warnings), refresh_status=refresh, remote_snapshot=remote_snapshot,
        **inventory, warnings=warnings)


def list_projects():
    projects = []; warnings = []; workspace = project.WORKSPACES_ROOT.resolve()
    if workspace.is_dir():
        for folder in sorted(workspace.iterdir()):
            if not folder.is_dir() or not (folder/'project.json').is_file(): continue
            try:
                base, data, notes = _project(folder.name)
                projects.append(dict(project=folder.name, title=data.get('system_title'),
                                     path=str(base), warnings=notes))
            except (ValueError, OSError) as exc: _warning(warnings, 'invalid_project', str(exc), folder)
    return dict(schema_version=SCHEMA_VERSION, queried_at=run.now(), projects=projects, warnings=warnings)


def list_runs(project_id, stage=None, component=None):
    base, _, warnings = _project(project_id)
    if stage is None and component is not None: raise ValueError('指定 component 时必须指定阶段')
    stages = [_stage(stage)] if stage is not None else list(STAGES)
    items = []
    for selected in stages:
        components = list(COMPONENTS.get(selected, (None,)))
        if component is not None:
            if component not in components: raise ValueError('component 与阶段不匹配')
            components = [component]
        for branch in components:
            parent = base/STAGES[selected]
            if branch: parent /= branch
            if parent.resolve() != parent:
                _warning(warnings, 'unsafe_run_directory', '阶段目录为软链接，未扫描', parent); continue
            if not parent.is_dir(): continue
            for folder in sorted(parent.iterdir(), key=lambda p: int(p.name[4:]) if run.RUN_RE.fullmatch(p.name) else -1):
                if not folder.is_dir() or not run.RUN_RE.fullmatch(folder.name): continue
                try:
                    item = get_run(project_id, selected, folder.name, branch)
                    items.append({k:item[k] for k in ('project','stage','component','run','calculation','workflow','paths','warnings')})
                except (ValueError, OSError) as exc: _warning(warnings, 'invalid_run', str(exc), folder)
    return dict(schema_version=SCHEMA_VERSION, queried_at=run.now(), project=project_id, runs=items, warnings=warnings)


def list_results(project_id, stage, run_id, component=None):
    item = get_run(project_id, stage, run_id, component)
    return {k:item[k] for k in ('schema_version','queried_at','project','stage','component','run','results','exports','available_actions','warnings')}
