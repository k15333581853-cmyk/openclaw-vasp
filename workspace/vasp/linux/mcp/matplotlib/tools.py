"""Project-specific MCP tools, loaded by the installed Matplotlib server."""
import contextlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import threading

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp')]
from core import project,run,workflow
from postprocess.backends.matplotlib import matplotlib_mcp as dispatch

if os.environ.get('VASP_MCP_WORKSPACES_ROOT'):
    project.WORKSPACES_ROOT=Path(os.environ['VASP_MCP_WORKSPACES_ROOT']).resolve()
_RENDER_LOCK=threading.RLock()


def prepared_plot(request_path,token):
    """A short-lived parent delegates only rendering; it retains the run lock."""
    path=Path(request_path).resolve()
    if not path.is_relative_to(project.WORKSPACES_ROOT.resolve()) or path.name!='mcp-request.json':
        raise ValueError('请求必须属于工作区内明确 run 的绘图日志')
    request=json.loads(path.read_text())
    if not hmac.compare_digest(str(request.get('token','')),token):raise ValueError('绘图请求令牌不匹配')
    folder=dispatch.resolve_run(request['project_id'],request['stage'],request['run_id'])
    logs=path.parent
    if logs.parent!=run.log_dir(folder).resolve()/'plotting' or not re.fullmatch('[0-9a-f]{32}',logs.name):
        raise ValueError('请求日志与项目/run 不一致')
    with workflow.lock(folder,name='mcp-'+logs.name):
        request=json.loads(path.read_text())
        if request.get('status')=='completed':return {'status':'completed','result':request['result'],'reused':True}
        if request.get('status')!='pending':raise RuntimeError('请求已执行或失败，不重复执行')
        if not workflow.alive({'pid':request.get('parent_pid'),'process_token':request.get('process_token')}):
            raise RuntimeError('调用进程已退出，不执行遗留请求')
        if not workflow.busy(folder):raise RuntimeError('父流程未持有 run 锁，拒绝并发绘图')
        request.update(status='running');workflow.atomic_json(path,request)
        try:
            with _RENDER_LOCK,contextlib.redirect_stdout(sys.stderr):
                if request['stage']=='cohp':
                    from postprocess.plotters.cohp import _render_results_native
                    result=_render_results_native(request['project_id'],request['run_id'])
                else:
                    export_id=request.get('export_id')
                    if not isinstance(export_id,str) or Path(export_id).name!=export_id or export_id in ('.','..'):
                        raise ValueError('必须明确指定导出批次')
                    batch=(folder/'output/vaspkit'/export_id).resolve()
                    if not batch.is_relative_to(folder/'output/vaspkit') or not batch.is_dir():raise ValueError('导出批次不存在或越界')
                    target=(folder/request['target']).resolve()
                    expected=folder/'output/plots'/request['stage']/export_id
                    if target.parent!=expected or not re.fullmatch('plot-[0-9]+',target.name) or not target.is_dir():
                        raise ValueError('图片目标目录不属于本次请求')
                    options=request.get('options',{})
                    if set(options)-{'energy_range'}:raise ValueError('不支持的绘图选项')
                    if 'energy_range' in options:
                        import math
                        bounds=options['energy_range']
                        if len(bounds)!=2 or not all(math.isfinite(float(x)) for x in bounds) or bounds[0]>=bounds[1]:raise ValueError('无效绘图能量范围')
                    from postprocess.backends.matplotlib.matplotlib_backend import render_batch
                    result=render_batch(folder,request['stage'],batch,target,logs,options)
            request.update(status='completed',result=result,finished_at=run.now());workflow.atomic_json(path,request)
            return dict(status='completed',result=result,reused=False)
        except Exception as exc:
            request.update(status='failed',error=str(exc),finished_at=run.now());workflow.atomic_json(path,request)
            raise


def register_tools(mcp):
    from fastmcp.utilities.types import Image

    def reply(folder,result):
        if result.get('status')=='failed':raise RuntimeError(result.get('error','绘图失败，原始数据保留'))
        items=[json.dumps(result,ensure_ascii=False)]
        artifacts=result.get('artifacts',[])
        files=[a['path'] for a in artifacts if a.get('kind')=='image']
        files+= [p for p in result.get('files',[]) if p.endswith('.png')]
        if files:
            image=(folder/files[0]).resolve()
            if image.is_relative_to(folder/'output') and image.is_file():items.append(Image(path=str(image)))
        return items

    @mcp.tool
    def vasp_plot_capabilities() -> dict:
        """List professional plotting tools, fixed-run requirements and output rules."""
        return dict(stages=['dos','band','cohp'],workspaces=str(project.WORKSPACES_ROOT),
                    plotting_only=True,submits_jobs=False,transport='MCP',
                    outputs='selected run/output; provenance in .run/logs',
                    requires=['project_id','run_id; explicit run-NNN','export_id for DOS/Band'],
                    tools=['vasp_plot_dos','vasp_plot_band','vasp_plot_cohp','vasp_list_results'],
                    defaults='DOS focuses -3~3 eV plus full range; PDOS spin and complete s/p/d summaries preserved')

    @mcp.tool
    def vasp_list_results(project_id: str, stage: str, run_id: str) -> dict:
        """Read existing results of one explicit DOS/Band/third-step COHP run. Does not calculate."""
        folder=dispatch.resolve_run(project_id,stage,run_id)
        batches=sorted(p.name for p in (folder/'output/vaspkit').glob('*') if p.is_dir())
        return dict(project_id=project_id,stage=stage,run_id=run_id,exports=batches,
                    images=sorted(str(p.relative_to(folder)) for p in (folder/'output').rglob('*.png')))

    def batch_plot(project_id,stage,run_id,export_id,energy_range,tool):
        folder=dispatch.resolve_run(project_id,stage,run_id)
        options={'energy_range':energy_range} if energy_range is not None else {}
        from postprocess.service import plot_result
        with _RENDER_LOCK,contextlib.redirect_stdout(sys.stderr),dispatch.native_tool(tool):
            result=plot_result(project_id,stage,run_id,export_id,options)
        return reply(folder,result)

    @mcp.tool
    def vasp_plot_dos(project_id: str, run_id: str, export_id: str, energy_range: list[float] | None = None) -> list:
        """Plot an existing 111/113/114/115 export. Reuses original data; no VASP/ VASPKIT submission.
        Preserves source hashes, spin signs, complete s/p/d sums, focus/full views and sequential directories.
        Example: project_id=Pd, run_id=run-001, export_id=111-total-DOS, energy_range=[-3,3]."""
        return batch_plot(project_id,'dos',run_id,export_id,energy_range,'vasp_plot_dos')

    @mcp.tool
    def vasp_plot_band(project_id: str, run_id: str, export_id: str, energy_range: list[float] | None = None) -> list:
        """Plot one existing VASPKIT 211 export and KLABELS; handles UP/DW/non-spin without extra Fermi shift."""
        return batch_plot(project_id,'band',run_id,export_id,energy_range,'vasp_plot_band')

    @mcp.tool
    def vasp_plot_cohp(project_id: str, run_id: str) -> list:
        """Replot one explicit 08_cohp/03_cohp run, annotate ICOHP, preserve warnings. Never resubmit calculations."""
        folder=dispatch.resolve_run(project_id,'cohp',run_id)
        with _RENDER_LOCK,contextlib.redirect_stdout(sys.stderr),dispatch.native_tool('vasp_plot_cohp'):
            result=dispatch.render_cohp(project_id,run_id)
        return reply(folder,dict(status='completed',project_id=project_id,run_id=run_id,**result))

    @mcp.tool
    def vasp_render_prepared_plot(request_path: str, token: str) -> dict:
        """Internal workflow rendering handoff. Requires a live parent's per-run request token; use vasp_plot_* for agents."""
        return prepared_plot(request_path,token)
