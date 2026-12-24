"""Persistent checkpoints and process locks, always below the selected run/.run."""
import contextlib
import fcntl
import json
import os
import tempfile
import threading
from pathlib import Path
from core import run
_HELD=set()


def atomic_json(path, data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+path.name,dir=path.parent)
    try:
        with os.fdopen(fd,'w') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


@contextlib.contextmanager
def lock(folder, name='workflow', blocking=False):
    path=Path(folder)/'.run'/f'{name}.lock';path.parent.mkdir(parents=True,exist_ok=True)
    key=(os.getpid(),threading.get_ident(),str(path.resolve()))
    if key in _HELD:
        yield
        return
    with path.open('a') as stream:
        try:fcntl.flock(stream,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:raise RuntimeError('该 run 正在被其他流程操作，请先查看进度')
        _HELD.add(key)
        try:yield
        finally:
            _HELD.discard(key)
            fcntl.flock(stream,fcntl.LOCK_UN)


def path(folder):return run.log_dir(folder)/'workflow/state.json'


def read(folder):return json.loads(path(folder).read_text())


def save(folder, state):
    state['updated_at']=run.now();atomic_json(path(folder),state)


def create(folder, project_id, stage, options=None):
    with lock(folder):
        if path(folder).exists():raise FileExistsError('该 run 已有流程，请选择继续')
        state=dict(version=1,project_id=project_id,stage=stage,run_id=Path(folder).name,
            status='ready',steps={},options=options or {},created_at=run.now())
        save(folder,state);return state


def reconcile_completed_manifest(folder,state):
    """Keep stage metadata in step with a successfully completed workflow."""
    if state.get('status')!='completed':return
    folder=Path(folder);targets=[folder]
    if state.get('stage')=='chgdiff' and folder.parent.name=='combined':
        targets=[folder.parent.parent/component/folder.name for component in ('combined','substrate','adsorbate')]
    for target in targets:
        if not run.manifest_path(target).is_file():continue
        metadata=run.read_manifest(target)
        if metadata.get('run_id')!=folder.name or metadata.get('project_id')!=state.get('project_id'):
            raise ValueError('完成状态与 run 元数据不匹配，拒绝更新')
        if metadata.get('status')!='completed':
            run.update_manifest(target,status='completed',timestamps={'completed_at':state.get('updated_at') or run.now()})


def execute(folder, steps):
    """Checkpoint only successful steps; interrupted steps must be idempotent."""
    with lock(folder):
        state=read(folder)
        if state['status']=='completed':
            reconcile_completed_manifest(folder,state)
            return state
        if state['status']=='cancelled':raise ValueError('已取消流程不能继续计算，请新建 run')
        state.update(status='running',pid=os.getpid(),process_token=process_token(os.getpid()));state.pop('error',None);save(folder,state)
        try:
            for name,action in steps:
                if state['steps'].get(name,{}).get('status')=='completed':continue
                state['current_step']=name;state['steps'][name]={'status':'running'};save(folder,state)
                result=action(state)
                if result is False:raise RuntimeError(name+' 未成功')
                state['steps'][name]={'status':'completed','result':result,'finished_at':run.now()};save(folder,state)
            state.update(status='completed',current_step=None)
            reconcile_completed_manifest(folder,state)
        except BaseException as exc:
            state.update(status='failed',error=f'{type(exc).__name__}: {exc}')
            save(folder,state);raise
        save(folder,state);return state


def busy(folder):
    try:
        with lock(folder):return False
    except RuntimeError:return True


def process_token(pid):
    try:
        # Linux process start time prevents a recycled PID being mistaken for this worker.
        fields=Path(f'/proc/{int(pid)}/stat').read_text().split(') ',1)[1].split()
        return None if fields[0]=='Z' else fields[19]
    except (OSError,ValueError,TypeError,IndexError):return None


def alive(state):
    return bool(state.get('process_token') and process_token(state.get('pid'))==state['process_token'])


def guarded(function, resolve_folder):
    from functools import wraps
    @wraps(function)
    def call(*args,**kwargs):
        folder=resolve_folder(*args,**kwargs)
        if folder is None or not Path(folder).exists():return function(*args,**kwargs)
        with lock(folder):return function(*args,**kwargs)
    return call
