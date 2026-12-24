"""Read-only structure checks and explicit, non-overwriting source intake."""
import json
from pathlib import Path
import shutil
import uuid

from core import project, run, workflow

INBOUND = (Path.home()/'.openclaw/media', Path.home()/'.codex/attachments')


def check_attachment(request):
    from remote.feishu_workflow import owner_session, STATE
    owner_session(request['session_key'])
    source = Path(request['path'])
    if not source.is_absolute() or source.resolve()!=source or not any(source.is_relative_to(p.resolve()) for p in INBOUND):
        raise ValueError('只接受宿主实际收到的附件绝对路径，不读取任意本机文件')
    if not source.is_file() or not 0 < source.stat().st_size <= 10*1024*1024:
        raise ValueError('结构附件必须为非空且不超过 10 MiB 的文件')
    format = 'cif' if source.suffix.lower()=='.cif' else 'vasp' if source.name.upper().startswith('POSCAR') or source.suffix.lower() in ('.vasp','.poscar') else None
    if not format:
        raise ValueError('当前仅接受 CIF/POSCAR/VASP 格式')
    from ase.io import read
    import numpy as np
    atoms = read(source,format=format)
    if not len(atoms) or not np.isfinite(atoms.positions).all() or not np.isfinite(atoms.cell.array).all() or atoms.cell.volume<=0:
        raise ValueError('结构为空、坐标/晶胞非有限值或晶胞体积无效')
    data = dict(status='checked',formula=atoms.get_chemical_formula(),atom_count=len(atoms),
                cell=atoms.cell.array.tolist(),pbc=atoms.pbc.tolist(),source_sha256=run.sha256(source),
                calculations_untouched=True)
    if 'import_source' in request and type(request['import_source']) is not bool:
        raise ValueError('import_source 必须为布尔值')
    if request.get('import_source'):
        pid=request['project_id']
        if project.sanitize_project_id(pid)!=pid:
            raise ValueError('项目名无效')
        root=project.local_project_root(pid)
        metadata=project.load(pid)
        if metadata.get('project_id')!=pid or root.resolve()!=root or (root/'00_source').resolve()!=root/'00_source':
            raise ValueError('项目身份或源目录不可信')
        destination=root/'00_source'/f'{uuid.uuid4().hex}-{source.name}'
        destination.parent.mkdir(parents=True,exist_ok=True)
        # Unique path plus exclusive creation; old source files remain intact.
        with source.open('rb') as src, destination.open('xb') as dst:
            shutil.copyfileobj(src,dst)
        receipt=dict(project_id=pid,source=str(source),destination=str(destination),sha256=data['source_sha256'],imported_at=run.now())
        workflow.atomic_json(STATE/'imports'/f'{uuid.uuid4().hex}.json',receipt)
        data.update(status='imported',path=str(destination),provenance=receipt)
    return data


def compare(request):
    from remote.feishu_workflow import owner_session
    from core import query
    from ase.io import read
    owner_session(request['session_key'])
    targets=request['targets']
    if not isinstance(targets,list) or not 2<=len(targets)<=10:
        raise ValueError('明确选择 2–10 个 run 进行比较')
    rows=[]
    for target in targets:
        if not isinstance(target,dict) or set(target)-{'project_id','stage','run_id','component'}:
            raise ValueError('比较目标字段无效')
        info=query.get_run(target['project_id'],target['stage'],target['run_id'],target.get('component'),False)
        if any(w['code'] in ('identity_mismatch','missing_record','invalid_record','unsafe_record','invalid_record_field') for w in info.get('warnings',[])):
            raise ValueError('比较目标身份不可信')
        folder=Path(info['paths']['local'])
        atoms=read(folder/'input/POSCAR',format='vasp')
        # Read energy from the existing local result, never fabricate from prose/history.
        energy=None
        outcar=folder/'output/OUTCAR'
        if outcar.is_file() and outcar.resolve().is_relative_to(folder):
            try:energy=float(read(outcar,format='vasp-out').get_potential_energy())
            except Exception:pass
        calc=info['calculation']
        rows.append(dict(**target,formula=atoms.get_chemical_formula(),atom_count=len(atoms),
                         energy_eV=energy,calculation=calc,source=run.read_manifest(folder),
                         freshness='local_history',warnings=info.get('warnings',[])))
    same=len({(r['formula'],r['atom_count']) for r in rows})==1
    return dict(status='completed',rows=rows,energy_comparable=same,
                warnings=['只读本地历史；同组成仍须核对参数与物理态。' if same else '组成/原子数不同，不直接按总能量排名。'],calculations_untouched=True)
