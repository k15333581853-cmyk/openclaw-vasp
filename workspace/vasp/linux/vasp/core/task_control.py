"""Durable submission intents and stop fences, independent of model context."""
import hashlib
import json
from pathlib import Path
from core import project, run, workflow

STATE_ROOT = Path.home()/'.local/state/vasp-research-agent/task-control'


def root(project_id):
    if not isinstance(project_id, str) or project.sanitize_project_id(project_id) != project_id:
        raise ValueError('无效项目身份')
    workspace = str(project.WORKSPACES_ROOT.resolve())
    return STATE_ROOT/hashlib.sha256(workspace.encode()).hexdigest()[:16]/project_id


def read(project_id):
    path = root(project_id)/'control.json'
    return json.loads(path.read_text()) if path.exists() else {'stopped': False, 'generation': 0}


def require_enabled(project_id):
    if read(project_id).get('stopped'):
        raise RuntimeError('项目已停止，禁止提交或恢复；用户明确要求后先 enable，再新建或恢复明确任务')


def set_enabled(project_id, enabled):
    with workflow.lock(root(project_id), 'submission', blocking=True):
        state = read(project_id)
        state.update(stopped=not enabled, generation=state.get('generation', 0)+1, updated_at=run.now())
        workflow.atomic_json(root(project_id)/'control.json', state)
        return state


def normalized(options):
    value = json.loads(json.dumps(options, sort_keys=True))
    value.pop('source_remote', None)
    if value.get('cif'):
        p = Path(value.pop('cif')).resolve()
        value['cif_sha256'] = run.sha256(p)
    return value


def start_once(project_id, stage, options, create, repeat_token=None):
    """Reserve before side effects. Ambiguous preparation blocks automatic retry."""
    key_data = dict(stage=stage, options=normalized(options), repeat_token=repeat_token)
    key = hashlib.sha256(json.dumps(key_data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    with workflow.lock(root(project_id), 'submission', blocking=True):
        require_enabled(project_id)
        ledger = root(project_id)/'intents'/f'{key}.json'
        if ledger.exists():
            saved = json.loads(ledger.read_text())
            if saved.get('folder'):
                folder = Path(saved['folder'])
                if workflow.path(folder).is_file():
                    require_run_enabled(folder)
                    return folder
            raise RuntimeError('相同请求已有提交意图但结果未确认；禁止自动重试，先核对 run 和回执')
        # Include workflows created before this guard was installed.
        if repeat_token is None:
            for path in sorted(project.local_project_root(project_id).glob('**/.run/logs/workflow/state.json')):
                saved = json.loads(path.read_text())
                if saved.get('stage') == stage and normalized(saved.get('options', {})) == key_data['options']:
                    folder = path.parents[3]
                    require_run_enabled(folder)
                    workflow.atomic_json(ledger, dict(folder=str(folder), recovered=True, request=key_data))
                    return folder
        workflow.atomic_json(ledger, dict(status='reserved', request=key_data, created_at=run.now()))
        folder = Path(create())
        workflow.atomic_json(ledger, dict(status='started', folder=str(folder), request=key_data, created_at=run.now()))
        return folder


def require_run_enabled(folder):
    folder = Path(folder)
    metadata = run.read_manifest(folder)
    require_enabled(metadata['project_id'])
    if (folder/'.run/stop.json').exists() or metadata.get('status') == 'cancelled':
        raise RuntimeError('该 run 已停止，禁止再次提交或恢复')
