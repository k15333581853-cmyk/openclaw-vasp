"""Bounded Agent-facing adapters; business analysis and renderers remain shared."""
import contextlib
import io
import json
import math
from pathlib import Path
import uuid
import threading
from core import query, run, workflow

OPERATIONS = {
    'check_structure': '只读检查明确的输入/弛豫结构、原子编号和来源哈希',
    'check_results': '只读列举结果与缺文件，不宣称科学验证',
    'analyze_bader': '已有 ACF/ZVAL 的全部元素统计及补充选择，保留历史分析',
    'extract_dos': '远端已完成 DOS 的 VASPKIT 提取并自动出图，不提交计算',
    'extract_band': '远端已完成 Band 的 VASPKIT 211 提取，不提交计算或自动绘图',
    'plot_dos': '明确导出批次的 DOS 重绘', 'plot_band': '明确导出批次的 Band 重绘',
    'plot_cohp': '已有 LOBSTER 数据重绘，不运行 LOBSTER',
    'plot_elf': '已有 ELFCAR 的原生 VESTA 出图',
    'plot_chgdiff': '已有 combined 差分数据的原生 VESTA 出图',
}
READ_ONLY = {'check_structure', 'check_results'}
_CONSOLE_LOCK=threading.RLock()


def capabilities():
    return dict(schema_version=1, operations=OPERATIONS, explicit_run_required=True,
                submits_calculations=False, deletes_results=False,
                directory_rules=dict(data='run/output/', logs='run/.run/logs/', metadata='run/.run/run.json'))


def _target(project_id, stage, run_id, component):
    info = query.get_run(project_id, stage, run_id, component)
    folder = Path(info['paths']['local'])
    fatal = {'missing_record', 'invalid_record', 'invalid_record_field', 'identity_mismatch', 'unsafe_record'}
    if any(w['code'] in fatal for w in info['warnings']):
        raise ValueError('项目/run 身份记录缺失或不一致，请先核对')
    metadata = run.read_manifest(folder)
    if metadata.get('project_id') != project_id or metadata.get('run_id') != run_id or metadata.get('stage') not in (info['stage'],info['stage_directory']):
        raise ValueError('必须有明确匹配的项目、阶段和 run 记录')
    # Existing code creates multiple children; never permit symlinks to redirect them.
    for name in ('input','output','.run'):
        base = folder/name
        if base.resolve() != base:
            raise ValueError('run 子目录包含软链接：'+name)
        if base.exists() and any(p.is_symlink() for p in base.rglob('*')):
            raise ValueError('run 子目录内包含软链接，请先核对：'+name)
    return folder, info


def _files(folder):
    return {str(p.relative_to(folder)):(p.stat().st_size,p.stat().st_mtime_ns)
            for base in (folder/'output',folder/'.run/logs') if base.exists()
            for p in base.rglob('*') if p.is_file() and not p.is_symlink()}


def _selection_requests(folder, requests):
    from core.structure_check import inspect_structure
    from postprocess.analysis.bader_analysis import atom_numbers
    from postprocess.extractors.dos import normalize_selections, build_input
    geometry = inspect_structure(folder)
    if not geometry['checks_passed']:
        raise ValueError('DOS POSCAR 与来源哈希不一致')
    if not isinstance(requests,list) or not requests or len(requests)>16:
        raise ValueError('requests 必须为 1–16 项提取请求')
    result=[]
    for item in requests:
        if not isinstance(item,dict) or set(item)-{'task','selections'}:
            raise ValueError('提取请求只接受 task 和 selections')
        task=str(item.get('task',''))
        selections=item.get('selections',[])
        if not isinstance(selections,list): raise ValueError('selections 必须为列表')
        pairs=[]
        for selection in selections:
            if not isinstance(selection,dict) or set(selection)-{'atoms','orbitals'} or not isinstance(selection.get('atoms'),str) or not isinstance(selection.get('orbitals',''),str):
                raise ValueError('每组选择使用 atoms 字符串和可选 orbitals 字符串')
            pairs.append((selection['atoms'],selection.get('orbitals','')))
        pairs=normalize_selections(task,pairs)
        build_input(task,pairs)
        if task in ('111','113') and pairs: raise ValueError('111/113 不接受原子分组')
        if task == '114' and pairs[0][1]: raise ValueError('114 不接受轨道选择；请使用 115')
        for atoms,_ in pairs:
            for token in atoms.split():
                if token=='all':continue
                if token[0].isdigit():atom_numbers(token,geometry['atom_count'])
                elif token not in geometry['elements']: raise ValueError('所选元素不在此 DOS 结构中：'+token)
        result.append((task,pairs))
    return result


def _dispatch(operation, folder, info, options):
    if operation == 'check_structure':
        from core.structure_check import inspect_structure
        return inspect_structure(folder,options.get('structure_role','input'))
    if operation == 'check_results':
        return {k:info[k] for k in ('calculation','workflow','postprocess','results','exports','available_actions')}
    if operation == 'analyze_bader':
        from postprocess.analysis.bader_analysis import analyze_run
        report = analyze_run(folder,options.get('groups'))
        report['groups']=[{k:v for k,v in g.items() if k!='atoms'} for g in report['groups']]
        return report
    if operation == 'extract_dos':
        from postprocess.extractors.dos import extract
        ok=extract(info['project'],info['run'],options['normalized_requests'])
        return dict(status='completed' if ok else 'failed', data_preserved=True,
                    error=None if ok else '提取或自动绘图失败，请查看本次日志与已保留的数据')
    if operation == 'extract_band':
        from postprocess.extractors.band import extract
        return extract(info['project'],info['run'],auto_plot=False)
    if operation == 'plot_cohp':
        from postprocess.plotters.cohp import render_results
        return render_results(info['project'],info['run'])
    from postprocess.service import plot_run
    return plot_run(folder,info['stage'],options.get('export_id'),options.get('plot_options'))


def _preflight(operation, folder, options):
    if operation=='extract_dos':
        options['normalized_requests']=_selection_requests(folder,options.get('requests'))
    if operation=='analyze_bader' and (folder/'input/POSCAR').exists():
        from core.structure_check import inspect_structure
        if not inspect_structure(folder)['checks_passed']:
            raise ValueError('Bader POSCAR 与准备时记录的哈希不一致')
    elif operation=='analyze_bader':
        metadata=run.read_manifest(folder)
        # The existing legacy analyzer can use an explicitly recorded combined
        # source; subject that source to the same identity/path checks first.
        _target(metadata['project_id'],'chgdiff',metadata.get('source_chgdiff_run'),'combined')
    if operation in ('plot_dos','plot_band'):
        export=options.get('export_id')
        if not isinstance(export,str) or not export or Path(export).name!=export or export in ('.','..'):
            raise ValueError('必须明确指定本 run 的导出批次')
        batch=folder/'output/vaspkit'/export
        if not batch.is_dir() or batch.resolve()!=batch:raise ValueError('导出批次不存在或路径不安全')
        settings=options.get('plot_options') or {}
        if set(settings)-{'energy_range'}:raise ValueError('仅支持 energy_range')
        if 'energy_range' in settings:
            bounds=settings['energy_range']
            if not isinstance(bounds,(list,tuple)) or len(bounds)!=2 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in bounds) or bounds[0]>=bounds[1]:
                raise ValueError('energy_range 必须为两个递增有限数值')
    if operation=='plot_chgdiff':
        # The original CLI renderer cleans incomplete attempts. Agent tools must
        # never let that cleanup remove someone else's historical directory.
        if any(p.is_dir() and not (p/'CHGDIFF.png').is_file() for p in (folder/'output/vesta').glob('plot-*')):
            raise ValueError('有未完成的历史差分图目录，请先人工核对；本工具不会清理它们')


def execute(operation, project_id, stage, run_id, component=None, **options):
    """Uniform envelope. Invalid input never starts work; failures retain generated data."""
    response=dict(schema_version=1, operation=operation, status='failed',
                  target=dict(project=project_id,stage=stage,component=component,run=run_id),
                  source=None, data=None, files=[], logs=[], warnings=[], error=None)
    receipt=None;folder=None;before=None;capture=io.StringIO()
    leases=contextlib.ExitStack()
    try:
        if operation not in OPERATIONS:raise ValueError('不支持的操作')
        allowed={'structure_role'} if operation=='check_structure' else {'groups'} if operation=='analyze_bader' else {'requests'} if operation=='extract_dos' else {'export_id','plot_options'} if operation.startswith('plot_') else set()
        if set(options)-allowed: raise ValueError('不支持的操作参数')
        folder,info=_target(project_id,stage,run_id,component)
        stage=info['stage'];response['target']['stage']=stage
        expected=operation.removeprefix('plot_').removeprefix('extract_')
        if operation not in READ_ONLY and stage!=('bader' if operation=='analyze_bader' else expected):
            raise ValueError('操作与所选阶段不一致')
        if stage=='cohp' and operation=='plot_cohp' and component!='03_cohp':raise ValueError('COHP 重绘只接受 03_cohp')
        if stage=='chgdiff' and operation=='plot_chgdiff' and component!='combined':raise ValueError('差分重绘只接受 combined')
        response['warnings']=list(info['warnings'])
        response['source']=dict(run_path=str(folder),upstream=info['upstream'],calculation=info['calculation'],
                                manifest_sha256=run.sha256(folder/'.run/run.json'))
        if operation in READ_ONLY:
            response['data']=_dispatch(operation,folder,info,options)
        else:
            _preflight(operation,folder,options)
            leases.enter_context(workflow.lock(folder))
            state=workflow.read(folder) if workflow.path(folder).exists() else {}
            if state.get('status')=='running' and workflow.alive(state):raise RuntimeError('该 run 的后台流程仍在运行')
            if info['calculation']['status'] in ('running','queued','held','waiting','suspended','exiting'):
                raise RuntimeError('run 仍有活动计算，暂不执行后处理')
            if operation.startswith('extract_'):
                with _CONSOLE_LOCK,contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
                    fresh=query.get_run(project_id,stage,run_id,component,refresh_remote=True)
                response['source']['calculation']=fresh['calculation']
                response['warnings'].extend(fresh.get('warnings',[]))
                if fresh['refresh_status']!='completed' or fresh['calculation']['status']!='completed':
                    raise RuntimeError('远端未核实为已完成，未执行提取：'+fresh['calculation']['status'])
            before=_files(folder)
            receipt=run.log_dir(folder)/'tools'/uuid.uuid4().hex
            receipt.mkdir(parents=True,exist_ok=False)
            workflow.atomic_json(receipt/'request.json',dict(operation=operation,target=response['target'],options=options,created_at=run.now()))
            with _CONSOLE_LOCK,contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
                response['data']=_dispatch(operation,folder,info,options)
            after=_files(folder)
            changed=[str(folder/p) for p,stamp in after.items() if before.get(p)!=stamp]
            response['files']=[p for p in changed if Path(p).is_relative_to(folder/'output')]
            response['logs']=[p for p in changed if Path(p).is_relative_to(folder/'.run/logs')]
            if response['data'].get('status')=='failed':
                raise RuntimeError(response['data'].get('error','后处理失败'))
        response['status']='completed'
    except Exception as exc:
        response['error']=dict(code='invalid_request' if isinstance(exc,(ValueError,FileNotFoundError,TypeError,KeyError)) else 'operation_failed',message=str(exc))
    finally:
        try:
            if receipt:
                # Include partial artifacts after a failed tool; never remove them.
                after=_files(folder)
                changed=[str(folder/p) for p,stamp in after.items() if before.get(p)!=stamp]
                response['files']=[p for p in changed if Path(p).is_relative_to(folder/'output')]
                response['logs']=[p for p in changed if Path(p).is_relative_to(folder/'.run/logs')]
                response['logs']+= [str(receipt/'console.txt'),str(receipt/'result.json')]
                (receipt/'console.txt').write_text(capture.getvalue())
                workflow.atomic_json(receipt/'result.json',response)
        finally:
            leases.close()
    return response
