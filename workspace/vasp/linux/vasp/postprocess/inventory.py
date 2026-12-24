"""Read-only result inventory. Stat files, never extract, render or hash large data."""
import os
from pathlib import Path

RAW = {
    'opt': ['output/OUTCAR', 'output/CONTCAR'],
    'static': ['output/OUTCAR', 'output/CONTCAR', 'output/CHGCAR'],
    'bader': ['input/POSCAR', 'output/ACF.dat', 'output/ZVAL.txt'],
    'chgdiff': ['output/CHGDIFF.vasp'],
    'dos': ['output/DOSCAR'], 'band': ['output/EIGENVAL'],
    'elf': ['input/ELFCAR'],
    'cohp': ['output/COHPCAR.lobster', 'output/ICOHPLIST.lobster'],
}


def scan_results(folder, stage, component=None):
    """Report available and expected files; readiness is not scientific validation."""
    folder = Path(folder).resolve()
    records = {}; warnings = []; exports = {}

    def add(relative, kind, batch=None):
        path = folder/relative
        if not path.resolve().is_relative_to(folder):
            warnings.append('结果路径越界，未读取：'+relative)
            return None
        try:
            exists = path.is_file()
            size = path.stat().st_size if exists else None
        except OSError:
            exists = False; size = None
            warnings.append('无法读取结果文件状态：'+relative)
        item = dict(kind=kind, path=str(path), relative_path=relative,
                    exists=exists, size_bytes=size, nonempty=bool(exists and size))
        if batch is not None: item['batch'] = batch
        records[relative] = item
        return item

    raw = RAW[stage]
    if stage == 'chgdiff' and component != 'combined':
        raw = ['output/OUTCAR', 'output/CHGCAR']
    if stage == 'cohp' and component != '03_cohp':
        raw = ['output/OUTCAR', 'output/CONTCAR']
    for name in raw: add(name, 'source_data')
    output = folder/'output'
    visited = 0
    if output.is_dir() and output.resolve().is_relative_to(folder):
        for directory, dirs, files in os.walk(output, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(directory)/d).is_symlink())
            for name in sorted(files):
                visited += 1
                if visited > 5000:
                    break
                path = Path(directory)/name
                relative = str(path.relative_to(folder)); parts = path.relative_to(output).parts
                kind = None; batch = None
                if path.suffix.lower() == '.png': kind = 'image'
                elif len(parts) >= 3 and parts[0] == 'vaspkit':
                    kind = 'export_data'; batch = parts[1]
                elif parts[0] == 'analysis' and path.suffix in ('.json', '.tsv', '.txt'):
                    kind = 'analysis_report'
                elif name in ('charges.json', 'BCF.dat', 'AVF.dat') or name.startswith('bond-strength'):
                    kind = 'analysis_report'
                if kind:
                    item = add(relative, kind, batch)
                    if item and batch:
                        exports.setdefault(batch, []).append(item)
            if visited > 5000:
                warnings.append('结果文件超过 5000，清单已截断；请缩小查询范围')
                break
    elif output.exists():
        warnings.append('output 不是有效的 run 内目录，未扫描')

    actions = []
    def action(name, required, batch=None):
        missing = [p for p in required if not records.get(p, {}).get('nonempty')]
        actions.append(dict(action=name, batch=batch, ready_by_files=not missing,
                            missing=missing, requires_validation=True))
    if stage in ('dos', 'band'):
        for batch, items in sorted(exports.items()):
            data = [x['relative_path'] for x in items if x['nonempty']]
            curves = [p for p in data if (Path(p).name.upper().startswith(('TDOS', 'PDOS'))
                       and Path(p).suffix == '.dat')] if stage == 'dos' else [p for p in data if 'REFORMATTED' in Path(p).name.upper() and 'BAND' in Path(p).name.upper()]
            required = curves or [f'output/vaspkit/{batch}/'+('TDOS/PDOS 数据' if stage == 'dos' else 'REFORMATTED_BAND 数据')]
            if stage == 'band': required += [f'output/vaspkit/{batch}/KLABELS']
            action('replot', required, batch)
    elif stage == 'bader': action('analyze_bader', raw)
    elif stage == 'elf': action('replot_elf', raw)
    elif stage == 'chgdiff' and component == 'combined': action('replot_chgdiff', raw)
    elif stage == 'cohp' and component == '03_cohp': action('replot_cohp', raw)
    return dict(results=sorted(records.values(), key=lambda x: x['relative_path']),
                exports=sorted(exports), available_actions=actions, warnings=warnings)
