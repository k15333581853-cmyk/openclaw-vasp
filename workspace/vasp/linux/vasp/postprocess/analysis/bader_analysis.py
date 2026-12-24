"""Local Bader atom selection and group statistics; no remote execution."""
import csv
import json
import math
import os
import re
from pathlib import Path
from ase.io import read
from ase.geometry import find_mic
from core import project, run
from postprocess.extractors.bader import analyze


def atom_numbers(value, count):
    if isinstance(value, str):
        numbers = []
        for token in value.replace(',', ' ').split():
            match = re.fullmatch(r'(\d+)(?:-(\d+))?', token)
            if not match:
                raise ValueError('原子编号使用 1,3,5-8 格式')
            first = int(match[1]); last = int(match[2] or first)
            if first < 1 or last < first or last > count:
                raise ValueError('原子编号超出结构范围')
            numbers.extend(range(first, last+1))
    else:
        numbers = list(value)
        if any(type(n) is not int or not 1 <= n <= count for n in numbers):
            raise ValueError('原子编号必须是范围内的整数')
    if not numbers:
        raise ValueError('原子选择不能为空')
    return sorted(set(numbers))


def select_group(atoms, spec):
    allowed = {'name','atoms','elements','center_atoms','center_elements','cutoff_angstrom','nearest_count'}
    if set(spec)-allowed:
        raise ValueError('不支持的分组字段')
    symbols = atoms.get_chemical_symbols(); count = len(atoms)
    selected = set(atom_numbers(spec['atoms'], count)) if 'atoms' in spec else set(range(1,count+1))
    for field in ('elements','center_elements'):
        if field in spec:
            if not isinstance(spec[field], list) or not spec[field] or set(spec[field])-set(symbols):
                raise ValueError('元素选择必须为结构中存在的元素列表')
    if 'elements' in spec:
        selected &= {i for i,s in enumerate(symbols,1) if s in spec['elements']}
    centers = set()
    if 'center_atoms' in spec:
        centers.update(atom_numbers(spec['center_atoms'], count))
    if 'center_elements' in spec:
        centers.update(i for i,s in enumerate(symbols,1) if s in spec['center_elements'])
    neighbors = any(k in spec for k in ('center_atoms','center_elements','cutoff_angstrom','nearest_count'))
    distances = {}
    if neighbors:
        nearest = spec.get('nearest_count')
        if nearest is not None and (type(nearest) is not int or nearest < 1):
            raise ValueError('最近邻数量必须为正整数')
        if nearest is not None and 'cutoff_angstrom' in spec:
            raise ValueError('最近 N 个与距离阈值是两种不同选择，请分别分析')
        cutoff = float(spec.get('cutoff_angstrom', float('inf') if nearest is not None else 0))
        if not centers or (nearest is None and not math.isfinite(cutoff)) or cutoff <= 0:
            raise ValueError('邻近选择需指定中心原子/元素及正的距离阈值')
        selected -= centers
        for number in selected:
            hits = []
            for center in sorted(centers):
                distance = float(atoms.get_distance(center-1,number-1,mic=True))
                if distance <= cutoff:
                    hits.append(dict(center_atom=center, distance_angstrom=distance))
            if hits:
                distances[number] = hits
        if nearest is not None:
            kept = {}
            for center in sorted(centers):
                candidates = sorted((hit['distance_angstrom'], number) for number, hits in distances.items() for hit in hits if hit['center_atom'] == center)
                if len(candidates) < nearest:
                    raise ValueError('候选原子少于请求的最近邻数量')
                if len(candidates) > nearest and abs(candidates[nearest][0]-candidates[nearest-1][0]) < 1e-4:
                    raise ValueError('最近邻边界存在等距原子，请明确编号或调整数量')
                for distance, number in candidates[:nearest]:
                    kept.setdefault(number, []).append(dict(center_atom=center,distance_angstrom=distance))
            distances = kept
        selected = set(distances)
    if not selected:
        raise ValueError('分组未选中任何原子：'+str(spec.get('name','')))
    return sorted(selected), distances


def analyze_run(folder, groups=None):
    folder=Path(folder).resolve(); manifest=run.read_manifest(folder)
    if manifest.get('stage') not in ('bader','03_bader') or manifest.get('run_id') != folder.name:
        raise ValueError('Bader run 与元数据不一致')
    source=dict(acf=folder/'output/ACF.dat',poscar=folder/'input/POSCAR',zval=folder/'output/ZVAL.txt')
    legacy_source = not source['poscar'].is_file()
    if legacy_source:
        source_run = manifest.get('source_chgdiff_run')
        if not source_run or not run.RUN_RE.fullmatch(source_run):raise ValueError('旧 Bader 缺少明确结构来源')
        combined=folder.parent.parent/'04_chgdiff/combined'/source_run
        upstream=run.read_manifest(combined)
        if upstream.get('run_id')!=source_run:raise ValueError('源结构 run 元数据不符')
        candidates=[combined/'input/POSCAR',combined/'POSCAR']
        candidates=[p for p in candidates if p.is_file()]
        if len(candidates)!=1:raise ValueError('来源 POSCAR 缺失或不唯一')
        source['poscar']=candidates[0]
        expected=upstream.get('components',{}).get('combined',{}).get('input_files',{}).get('POSCAR',{}).get('sha256')
        expected=expected or upstream.get('input_files',{}).get('POSCAR',{}).get('sha256')
        if not expected or run.sha256(source['poscar'])!=expected:raise ValueError('旧 Bader 源结构哈希不匹配')
    rows=analyze(**source); atoms=read(source['poscar'],format='vasp')
    for row, position in zip(rows,atoms.positions):
        row.update(net_charge=-row['electron_gain'],position_angstrom=position.tolist())
    if groups is not None and (not isinstance(groups,list) or not groups):
        raise ValueError('至少指定一个补充分组')
    additional=[] if groups is None else [dict(g) for g in groups]
    names=[g.get('name') for g in additional]
    if any(not isinstance(name,str) or not name.strip() or '\n' in name or '\t' in name for name in names) or len(set(names))!=len(names):
        raise ValueError('分组名称需非空、唯一且不含换行或制表符')
    groups=[dict(name=element,elements=[element]) for element in dict.fromkeys(atoms.get_chemical_symbols())]
    element_names={g['name'] for g in groups}
    used=element_names|set(names)
    for spec in additional:
        if spec['name'] in element_names:
            stem='additional:'+spec['name'];name=stem;index=2
            while name in used:name=f'{stem}-{index}';index+=1
            spec['name']=name;used.add(name)
    base_count=len(groups)
    groups+=additional
    # Before geometric selection, verify ACF coordinates match this POSCAR under PBC.
    if legacy_source or any('center_atoms' in g or 'center_elements' in g for g in groups):
        positions=[]
        for line in source['acf'].read_text().splitlines():
            fields=line.split()
            if fields and fields[0].isdigit():positions.append(list(map(float,fields[1:4])))
        import numpy as np
        displacement=np.asarray(positions)-atoms.positions
        if not np.isfinite(displacement).all():raise ValueError('ACF 坐标无效')
        _, lengths=find_mic(displacement,atoms.cell,pbc=atoms.pbc)
        if max(lengths)>0.002:
            raise ValueError('ACF 坐标与 POSCAR 不一致，拒绝定位邻近原子')
    results=[]
    for group_index,spec in enumerate(groups):
        numbers,distances=select_group(atoms,spec)
        members=[dict(rows[n-1],neighbors=distances.get(n,[])) for n in numbers]
        stats={}
        for key in ('zval','electrons','electron_gain','net_charge'):
            total=math.fsum(r[key] for r in members)
            stats[key+'_sum']=total;stats[key+'_mean']=total/len(members)
        results.append(dict(name=spec['name'],kind='element' if group_index<base_count else 'additional',atom_numbers=numbers,count=len(numbers),statistics=stats,atoms=members))
    root=folder/'output/analysis';root.mkdir(parents=True,exist_ok=True)
    logs=run.log_dir(folder)/'analysis';logs.mkdir(parents=True,exist_ok=True)
    numbers=[int(m.group(1)) for parent in (root,logs) for p in parent.iterdir()
             if (m:=re.fullmatch(r'analysis-(\d+)(?:\.json)?',p.name))]
    index=max(numbers,default=0)+1
    while True:
        analysis_id=f'analysis-{index:03d}';output=root/analysis_id;record_path=logs/(analysis_id+'.json')
        try:
            with record_path.open('x') as stream:stream.write('{"status":"reserved"}\n')
        except FileExistsError:index+=1;continue
        try:output.mkdir(exist_ok=False)
        except FileExistsError:index+=1;continue
        break
    columns=['group','atom','element','zval','electrons','electron_gain','net_charge','center_atom','distance_angstrom']
    with (output/'atoms.tsv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns,delimiter='\t');writer.writeheader()
        for group in results:
            for member in group['atoms']:
                # One line per atom; all nearby centers are recorded in the same line.
                writer.writerow(dict(group=group['name'],**{k:member[k] for k in columns[1:7]},
                    center_atom=','.join(str(n['center_atom']) for n in member['neighbors']),
                    distance_angstrom=','.join(f"{n['distance_angstrom']:.6f}" for n in member['neighbors'])))
    stat_columns=list(results[0]['statistics'])
    with (output/'groups.tsv').open('w',newline='') as stream:
        writer=csv.writer(stream,delimiter='\t');writer.writerow(['group','count','atom_numbers']+stat_columns)
        for group in results:writer.writerow([group['name'],group['count'],','.join(map(str,group['atom_numbers']))]+[group['statistics'][k] for k in stat_columns])
    report=['Bader 分组分析（电子数单位 e）',
        '获得电子量 = Bader 电子数 - ZVAL；正值为获得电子。净电荷符号相反。',
        '参考为中性原子的价电子数；不是吸附前后两份 ACF 的差值。',
        '邻近按 POSCAR 周期性最小镜像距离选择：支持阈值内全部或每个中心最近 N 个；不等同于化学键确认。',
        '不同组可能重叠；组内同一原子仅计一次，不应将重叠组直接相加。','']
    for group in results:
        if group is results[0]:report.extend(['一、全部原子的按元素统计（基础结果）',''])
        elif group['kind']=='additional' and results[results.index(group)-1]['kind']=='element':
            report.extend(['二、补充分组 / 邻近原子统计（不替代基础结果）',''])
        stats = group['statistics']
        report.extend([
            f"{group['name']}: 原子编号 {group['atom_numbers']}，数量 {group['count']}",
            "项目                  总量 (e)          平均值 (e/原子)",
            f"ZVAL（中性价电子）    {stats['zval_sum']:.8f}    {stats['zval_mean']:.8f}",
            f"Bader 电子数          {stats['electrons_sum']:.8f}    {stats['electrons_mean']:.8f}",
            f"获得电子量            {stats['electron_gain_sum']:+.8f}    {stats['electron_gain_mean']:+.8f}",
            f"净电荷                {stats['net_charge_sum']:+.8f}    {stats['net_charge_mean']:+.8f}",
            "",
        ])
    if not additional:
        report.extend(['二、补充分析','本次未指定编号或邻近筛选参数，因此未执行补充分析。',''])
    (output/'report.txt').write_text('\n'.join(report)+'\n')
    result=dict(status='completed',analysis_id=analysis_id,source_run=folder.name,groups=results,
        output=str(output.relative_to(folder)),created_at=run.now())
    (output/'analysis.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    record=dict(result,requests=groups,sources={name:dict(path=os.path.relpath(path,folder),sha256=run.sha256(path)) for name,path in source.items()})
    record_path.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    print('Bader 文本分析：'+str(output/'report.txt'))
    return result


def analyze_project(project_id,run_id,groups=None):
    if project.sanitize_project_id(project_id)!=project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('项目名或 run 无效')
    return analyze_run(run.run_path(project.local_project_root(project_id),'bader',run_id),groups)
