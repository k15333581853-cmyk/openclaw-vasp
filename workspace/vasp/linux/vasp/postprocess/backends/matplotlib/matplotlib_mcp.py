"""Real stdio MCP handoff; the parent owns the run lock during rendering."""
import contextlib
from contextvars import ContextVar
import json
import os
from pathlib import Path
import subprocess
import uuid
from core import project,run,workflow

_ACTIVE_TOOL=ContextVar('matplotlib_mcp_tool',default=None)

# The service owns its environment; the VASP root .venv stays independent.
from core.service_env import service_python as _service_python


@contextlib.contextmanager
def native_tool(name):
    """Only MCP server handlers and isolated renderer tests enter this context."""
    token=_ACTIVE_TOOL.set(name)
    try:yield
    finally:_ACTIVE_TOOL.reset(token)


def resolve_run(project_id,stage,run_id):
    if project.sanitize_project_id(project_id)!=project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('必须明确指定有效项目和 run-NNN')
    if stage not in ('dos','band','cohp'):raise ValueError('仅支持 DOS/Band/COHP')
    root=project.WORKSPACES_ROOT.resolve()
    relative='08_cohp/03_cohp' if stage=='cohp' else run.STAGE_DIRS[stage]
    folder=(project.local_project_root(project_id)/relative/run_id).resolve()
    if not folder.is_relative_to(root):raise ValueError('run 超出工作区')
    metadata=run.read_manifest(folder)
    if metadata.get('project_id')!=project_id or metadata.get('run_id')!=run_id or metadata.get('stage') not in (stage,run.STAGE_DIRS.get(stage)):
        raise ValueError('run 元数据与目标不一致')
    return folder


def _handoff(folder,stage,logs,export_id=None,target=None,options=None):
    metadata=run.read_manifest(folder)
    canonical=resolve_run(metadata['project_id'],stage,folder.name)
    if canonical!=folder.resolve():raise ValueError('目标不是明确项目的标准 run')
    logs=logs.resolve()
    if not logs.is_relative_to(run.log_dir(folder).resolve()):raise ValueError('MCP 日志超出所属 run')
    logs.mkdir(parents=True,exist_ok=True)
    token=uuid.uuid4().hex
    request=dict(version=1,status='pending',project_id=metadata['project_id'],stage=stage,run_id=folder.name,
                 export_id=export_id,options=options or {},target=str(target.relative_to(folder)) if target else None,
                 token=token,parent_pid=os.getpid(),process_token=workflow.process_token(os.getpid()),created_at=run.now())
    request_file=logs/'mcp-request.json';workflow.atomic_json(request_file,request)
    python=_service_python('matplotlib')
    env=os.environ.copy();env['VASP_MCP_WORKSPACES_ROOT']=str(project.WORKSPACES_ROOT.resolve())
    proc=subprocess.run([str(python),str(Path(__file__).with_name('matplotlib_mcp_bridge.py')),
                         str(request_file),token,str(logs/'mcp-response.json')],
                        env=env,capture_output=True,text=True,timeout=180)
    workflow.atomic_json(logs/'mcp-client.json',dict(transport='MCP stdio',tool='vasp_render_prepared_plot',
                         returncode=proc.returncode,stdout=proc.stdout,stderr=proc.stderr,finished_at=run.now()))
    if proc.returncode:raise RuntimeError('Matplotlib MCP 调用失败，原始数据保留；日志：'+str(logs))
    response=json.loads((logs/'mcp-response.json').read_text())
    if response.get('status')!='completed':raise RuntimeError('Matplotlib MCP 未完成绘图')
    return response['result'],dict(transport='MCP stdio',tool='vasp_render_prepared_plot',record=str((logs/'mcp-response.json').relative_to(folder)))


def render_batch(folder,stage,batch,target,logs,options):
    if _ACTIVE_TOOL.get():
        from postprocess.backends.matplotlib.matplotlib_backend import render_batch as render
        return render(folder,stage,batch,target,logs,options),dict(transport='MCP',tool=_ACTIVE_TOOL.get())
    return _handoff(folder,stage,logs,batch.name,target,options)


def render_cohp(project_id,run_id):
    folder=resolve_run(project_id,'cohp',run_id)
    with workflow.lock(folder):
        if _ACTIVE_TOOL.get():
            from postprocess.plotters.cohp import _render_results_native
            summary=_render_results_native(project_id,run_id)
            summary['renderer']=dict(transport='MCP',tool=_ACTIVE_TOOL.get())
            return summary
        logs=run.log_dir(folder)/'plotting'/uuid.uuid4().hex
        summary,trace=_handoff(folder,'cohp',logs)
        summary['renderer']=trace
        return summary
