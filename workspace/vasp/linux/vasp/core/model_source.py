"""Read-only model selection and pinned calculation provenance; no model dependencies."""
import json
import re
from pathlib import Path
from core import project, run


def records():
    root = project.WORKSPACES_ROOT / '00_models'
    if root.is_symlink():
        raise ValueError('模型根目录不可为软链接')
    for path in sorted(root.glob('*/run-*/.run/run.json')):
        folder = path.parents[1]
        if any(p.is_symlink() for p in [folder.parent, folder, folder/'output', path.parent, path]):
            raise ValueError('模型路径不可为软链接')
        data = json.loads(path.read_text())
        if data.get('storage_kind') == 'model':
            yield folder, data


def resolve(name=None, structure_id=None, run_id=None):
    if not name and not structure_id:
        raise ValueError('必须明确模型名或 structure_id')
    matches = []
    for folder, data in records():
        if structure_id and data.get('structure_id') != structure_id:
            continue
        if name and name.casefold() not in {str(data.get(k, '')).casefold() for k in ('name', 'material_name')}:
            continue
        if run_id and data.get('run_id') != run_id:
            continue
        matches.append(dict(name=data['name'], material_name=data['material_name'],
                            run_id=data['run_id'], structure_id=data['structure_id'],
                            poscar_sha256=data.get('hashes', {}).get('output/POSCAR'),
                            path=str(folder)))
    if len(matches) != 1:
        return dict(status='needs_selection' if matches else 'not_found', candidates=matches,
                    model_count=len(matches), calculations_untouched=True)
    selected = matches[0]
    source = dict(structure_id=selected['structure_id'], poscar_sha256=selected['poscar_sha256'])
    verify(source)
    return dict(status='resolved', model=selected, source_model=source,
                suggested_project_id=selected['material_name'], calculations_untouched=True)


def verify(source):
    if (not isinstance(source, dict) or set(source) != {'structure_id', 'poscar_sha256'}
            or not re.fullmatch(r'structure-[0-9a-f]{32}', str(source.get('structure_id')))
            or not re.fullmatch(r'[0-9a-f]{64}', str(source.get('poscar_sha256')))):
        raise ValueError('模型来源必须包含明确 structure_id 和 poscar_sha256；先 resolve_model')
    matches = [(folder, data) for folder, data in records()
               if data.get('structure_id') == source['structure_id']]
    if len(matches) != 1:
        raise ValueError('模型不存在或编号重复，不能计算')
    folder, data = matches[0]
    if folder.name != data.get('run_id') or folder.parent.name != data.get('material_name'):
        raise ValueError('模型目录与记录身份不一致')
    cif_name = 'output/' + folder.parent.name + '.cif'
    for relative in ('output/POSCAR', cif_name, 'output/structure.json'):
        path = folder / relative
        expected = data.get('hashes', {}).get(relative)
        if path.is_symlink() or not path.is_file() or path.resolve().parent != (folder/'output').resolve():
            raise ValueError('模型结构文件缺失或路径不安全：' + relative)
        if not expected or run.sha256(path) != expected:
            raise ValueError('模型结构文件哈希不匹配：' + relative)
    if run.sha256(folder/'output/POSCAR') != source['poscar_sha256']:
        raise ValueError('模型与选定时哈希不一致，请重新选择模型')
    return dict(kind='model', structure_id=data['structure_id'], material_name=data['material_name'],
                model_run_id=data['run_id'], model_path=str(folder),
                poscar=str(folder/'output/POSCAR'), poscar_sha256=source['poscar_sha256'],
                cif=str(folder/cif_name), cif_sha256=data['hashes'][cif_name])
