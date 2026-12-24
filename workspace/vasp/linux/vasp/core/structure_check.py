"""Read-only geometry checks, with explicit input/relaxed structure provenance."""
from collections import Counter
from pathlib import Path
import re
import numpy as np
from ase.io.vasp import read_vasp_configuration
from core import run


def inspect_structure(folder, role='input'):
    folder = Path(folder)
    relative = {'input':'input/POSCAR', 'relaxed':'output/CONTCAR'}.get(role)
    if relative is None:
        raise ValueError('structure_role 仅支持 input 或 relaxed，不自动猜测结构')
    source = folder/relative
    if source.resolve() != source or not source.is_file():
        raise ValueError('结构文件缺失或包含软链接：'+str(source))
    if source.stat().st_size > 16*1024*1024:
        raise ValueError('结构文件超过 16 MiB，请人工检查')
    # Reject VASP4 rather than letting ASE guess species from sibling POTCAR files.
    lines = source.read_text().splitlines()
    if len(lines) < 8 or all(x.isdigit() for x in lines[5].split()):
        raise ValueError('需要包含明确元素符号的 VASP5 结构')
    with source.open() as stream:
        atoms = read_vasp_configuration(stream)
    if not len(atoms) or not np.isfinite(atoms.cell.array).all() or not np.isfinite(atoms.positions).all() or atoms.get_volume() <= 1e-10:
        raise ValueError('晶胞或坐标无效')
    digest = run.sha256(source)
    manifest = run.read_manifest(folder)
    expected = manifest.get('input_files', {}).get('POSCAR', {}).get('sha256') if role == 'input' else None
    issues = []
    if expected and expected != digest:
        issues.append(dict(code='structure_hash_mismatch', message='POSCAR 与准备时记录的哈希不符'))
    if not expected:
        issues.append(dict(code='structure_hash_unrecorded', message='未记录此结构的参考哈希，未宣称来源已验证'))
    declared_elements=lines[5].split()
    input_checks={}
    potcar=folder/'input/POTCAR'
    if potcar.is_file():
        if potcar.resolve()!=potcar or potcar.stat().st_size>16*1024*1024:
            raise ValueError('POTCAR 路径不安全或超过 16 MiB')
        species=re.findall(r'VRHFIN\s*=\s*([A-Z][a-z]?)\s*:',potcar.read_text(errors='replace'))
        matches=species==declared_elements
        input_checks['potcar']=dict(path=str(potcar),elements=species,matches_structure=matches,sha256=run.sha256(potcar))
        if not matches:
            issues.append(dict(code='potcar_elements_mismatch',message='POTCAR 元素顺序与结构不符或无法识别'))
    else:
        input_checks['potcar']=dict(status='not_available',matches_structure=None)
    recorded_checks=[]
    for name,record in manifest.get('input_files',{}).items():
        if name not in ('INCAR','KPOINTS','POTCAR') or not isinstance(record,dict) or not record.get('sha256'):continue
        path=folder/'input'/name
        valid=path.is_file() and path.resolve()==path
        digest_input=run.sha256(path) if valid else None
        matches=digest_input==record['sha256']
        recorded_checks.append(dict(path=str(path),sha256=digest_input,recorded_sha256=record['sha256'],matches=matches))
        if not matches:issues.append(dict(code='input_hash_mismatch',message=name+' 缺失或与准备时哈希不符'))
    input_checks['recorded_files']=recorded_checks
    return dict(structure_role=role, source=dict(path=str(source), sha256=digest,
                recorded_sha256=expected, hash_matches=(digest == expected) if expected else None),
                atom_count=len(atoms), elements=dict(Counter(atoms.get_chemical_symbols())),
                cell_angstrom=atoms.cell.array.tolist(), volume_angstrom3=float(atoms.get_volume()),
                atoms=[dict(atom=i, element=s, position_angstrom=p.tolist(), fractional=f.tolist())
                       for i,(s,p,f) in enumerate(zip(atoms.get_chemical_symbols(),atoms.positions,atoms.get_scaled_positions(wrap=False)),1)],
                input_consistency=input_checks,
                checks_passed=not any(x['code'] in ('structure_hash_mismatch','potcar_elements_mismatch','input_hash_mismatch') for x in issues),
                warnings=issues, interpretation='编号从 1 开始；几何检查不判断成键或计算收敛。')
