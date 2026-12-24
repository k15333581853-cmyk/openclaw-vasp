"""Shared, non-interactive plotting service for CLI, workflows and MCP."""
import json
import math
import uuid
from pathlib import Path
from core import project, run

SUPPORTED = {'chgdiff', 'dos', 'band', 'elf'}


def plot_result(project_id, stage, run_id, export_id=None, options=None):
    if project.sanitize_project_id(project_id) != project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('无效项目名或 run')
    stage = next((key for key in SUPPORTED if stage in (key, run.STAGE_DIRS[key])), stage)
    root = project.local_project_root(project_id)
    folder = root/'04_chgdiff/combined'/run_id if stage == 'chgdiff' else run.run_path(root, stage, run_id)
    return plot_run(folder, stage, export_id, options, project_id)


def plot_run(folder, stage, export_id=None, options=None, project_id=None):
    from core.workflow import lock
    with lock(folder):
        return _plot_run(folder,stage,export_id,options,project_id)


def _plot_run(folder, stage, export_id=None, options=None, project_id=None):
    """Plot one fixed run; return structured success/failure and preserve inputs."""
    folder = Path(folder).resolve()
    if stage not in SUPPORTED:
        raise ValueError('仅支持 chgdiff/dos/band/elf')
    manifest = run.read_manifest(folder)
    if manifest.get('run_id') != folder.name or not run.RUN_RE.fullmatch(folder.name):
        raise ValueError('run 元数据与目录不一致')
    if manifest.get('stage') not in (stage, run.STAGE_DIRS[stage]):
        raise ValueError('阶段与 run 元数据不一致')
    if project_id and manifest.get('project_id') != project_id:
        raise ValueError('项目与 run 元数据不一致')
    options = dict(options or {})
    allowed = {'energy_range'} if stage in ('dos', 'band') else {'width', 'height'} if stage == 'elf' else set()
    if set(options)-allowed:
        raise ValueError('不支持的绘图选项')
    if 'energy_range' in options:
        bounds = [float(v) for v in options['energy_range']]
        options['energy_range'] = bounds
        if len(bounds) != 2 or not all(math.isfinite(float(v)) for v in bounds) or bounds[0] >= bounds[1]:
            raise ValueError('能量范围必须是两个递增有限数值')
    batch = None
    if stage in ('dos', 'band'):
        if not export_id or Path(export_id).name != export_id or export_id in ('.', '..'):
            raise ValueError('DOS/Band 必须明确指定导出批次')
        batch = (folder/'output/vaspkit'/export_id).resolve()
        if not batch.is_relative_to(folder/'output/vaspkit') or not batch.is_dir():
            raise ValueError('导出批次不存在或超出所属 run')
    elif export_id is not None:
        raise ValueError('该阶段不接受导出批次')
    operation = uuid.uuid4().hex
    logs = run.log_dir(folder)/'plotting'/operation
    logs.mkdir(parents=True, exist_ok=False)
    result = dict(status='running', operation_id=operation, stage=stage,
        project_id=manifest.get('project_id'), source_run=folder.name, export_id=export_id,
        options=options, artifacts=[], warnings=[], created_at=run.now())
    try:
        if stage == 'chgdiff':
            from postprocess.backends.vesta.vesta_chgdiff import render
            report = render(folder)
            result['artifacts'] = [dict(kind='image', path=report['image'])]
        elif stage == 'elf':
            from postprocess.plotters.elf import render
            image = render(manifest['project_id'], folder.name, **options)
            image = Path(image).resolve()
            if not image.is_relative_to(folder/'output'):
                raise ValueError('ELF 图片超出所属 run')
            result['artifacts'] = [dict(kind='image', path=str(image.relative_to(folder)))]
        else:
            base=folder/'output/plots'/stage/export_id
            if stage in ('dos','band'):
                import re
                base.mkdir(parents=True,exist_ok=True)
                numbers=[int(m.group(1)) for p in base.iterdir() if (m:=re.fullmatch(r'plot-(\d+)',p.name))]
                target=base/f'plot-{max(numbers,default=0)+1:03d}'
            else:target=base/operation
            target.mkdir(parents=True, exist_ok=False)
            from postprocess.backends.matplotlib.matplotlib_mcp import render_batch
            result['artifacts'],result['renderer']=render_batch(folder,stage,batch,target,logs,options)
        for artifact in result['artifacts']:
            path = folder/artifact['path']
            if not path.is_file() or not path.stat().st_size:
                raise ValueError('未生成有效结果文件')
        if not result['artifacts']:
            raise ValueError('未生成图片')
        result['status'] = 'completed'
    except Exception as exc:
        result.update(status='failed', error=f'{type(exc).__name__}: {exc}', data_preserved=True)
    result['finished_at'] = run.now()
    result['record'] = str((logs/'result.json').relative_to(folder))
    (logs/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(f"{stage} 出图状态：{result['status']}；记录：{logs/'result.json'}")
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description='仅使用已有数据统一出图，不提交计算')
    parser.add_argument('project_id')
    parser.add_argument('stage', choices=sorted(SUPPORTED))
    parser.add_argument('--run', required=True)
    parser.add_argument('--export-id')
    parser.add_argument('--energy-range', nargs=2, type=float)
    args = parser.parse_args()
    options = {'energy_range':args.energy_range} if args.energy_range else {}
    result = plot_result(args.project_id, args.stage, args.run, args.export_id, options)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
