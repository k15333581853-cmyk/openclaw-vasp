"""Structure sources, transformations and exports; never submits calculations."""
import hashlib
import json
import os
import re
import shutil
import uuid
import fcntl
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from pymatgen.core import Structure, Lattice, Element
from pymatgen.io.vasp import Poscar
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

MAX_ATOMS = 2000


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def validate(structure, minimum_distance=0.5):
    if not structure.is_ordered:
        raise ValueError('部分占位结构必须先明确有序化方案')
    if not 0 < len(structure) <= MAX_ATOMS:
        raise ValueError(f'原子数必须在 1–{MAX_ATOMS} 之间')
    if not np.isfinite(structure.lattice.matrix).all() or structure.volume < 1e-6:
        raise ValueError('晶胞无效或体积为零')
    if not np.isfinite(structure.frac_coords).all():
        raise ValueError('坐标包含非有限值')
    # Include periodic images of the same atom (important for isolated atoms).
    neighbors = structure.get_neighbor_list(minimum_distance)
    if len(neighbors[2]):
        raise ValueError(f'存在小于 {minimum_distance} Å 的周期性原子间距')
    return {'atoms': len(structure), 'formula': structure.composition.formula,
            'lattice_angstrom': structure.lattice.matrix.tolist(),
            'volume_angstrom3': structure.volume,
            'minimum_distance_threshold_angstrom': minimum_distance,
            'geometry_check': 'passed', 'scientific_validation': 'not_performed'}


class Library:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get('MODELING_OUTPUT_ROOT',
            str(Path(__file__).resolve().parents[4] / 'workspaces' / '00_models'))).expanduser().resolve()
        self.reference_root = Path(os.environ.get('STRUCTURE_LIBRARY_ROOT',
            str(root) if root is not None else '~/.local/share/vasp-research-agent/structures')).expanduser().resolve()

    def records(self):
        records = list(self.root.glob('*/run-*/.run/run.json'))
        records += list(self.root.glob('structure-*/.run/run.json'))
        records += list(self.root.glob('collections/*/models/structure-*/.run/run.json'))
        records += list(self.root.glob('collections/*/models/*/run-*/.run/run.json'))
        if self.reference_root != self.root:
            records += list(self.reference_root.glob('structure-*/.run/run.json'))
            records += list(self.reference_root.glob('collections/*/models/structure-*/.run/run.json'))
        return sorted(set(records))

    def entry(self, structure_id):
        if not re.fullmatch(r'structure-[0-9a-f]{32}', structure_id):
            raise ValueError('非法结构编号；请先查询结构库')
        matches = [p.parents[1] for p in self.records()
                   if json.loads(p.read_text()).get('structure_id') == structure_id]
        if len(matches) != 1:
            raise ValueError('结构不存在、未完成或编号重复')
        return matches[0]

    @contextmanager
    def allocation(self, material_name):
        self.root.mkdir(parents=True, exist_ok=True)
        locks = self.root / '.run' / 'logs'
        locks.mkdir(parents=True, exist_ok=True)
        with (locks / 'allocation.lock').open('a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            folder = self.root / material_name
            if folder.is_symlink():
                raise ValueError('材料目录不可为符号链接')
            folder.mkdir(exist_ok=True)
            numbers = [int(p.name[4:]) for p in folder.glob('run-*')
                       if re.fullmatch(r'run-[0-9]+', p.name)]
            run_id = f"run-{max(numbers, default=0)+1:03d}"
            yield folder / run_id

    def get(self, structure_id, *, allow_missing_preview=False):
        path = self.entry(structure_id)
        record = json.loads((path / '.run/run.json').read_text())
        for name, digest in record['hashes'].items():
            if allow_missing_preview and name == 'output/preview.png' and not (path / name).exists():
                continue
            if _hash(path / name) != digest:
                raise ValueError('结构库文件哈希不匹配：' + name)
        return record

    def load(self, structure_id):
        record = self.get(structure_id)
        return Structure.from_file(self.entry(structure_id) / 'output/structure.json'), record

    def search(self, query='', limit=20):
        if not 1 <= limit <= 100:
            raise ValueError('limit 必须为 1–100')
        results = []
        for path in self.records():
            data = json.loads(path.read_text())
            if query.casefold() in json.dumps(data, ensure_ascii=False).casefold():
                results.append(data)
                if len(results) == limit:
                    break
        return {'structures': results, 'limit': limit, 'library_root': str(self.reference_root),
                'modeling_root': str(self.root)}

    def save(self, structure, name, operation, source, parameters, source_file=None):
        check = validate(structure)
        check['export_notes'] = ['POSCAR 不保存氧化态，原始氧化态保留在 structure.json/CIF。'] if any(hasattr(site.specie, 'oxi_state') for site in structure) else []
        # POSCAR keeps input site order; no silent sorting of selected atom IDs.
        poscar = Poscar(structure, sort_structure=False)
        identifier = 'structure-' + uuid.uuid4().hex
        material_name = re.split(r'[（(]', name, maxsplit=1)[0].strip()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', material_name):
            material_name = '-'.join(str(el) + (str(int(n)) if n != 1 else '')
                                     for el, n in structure.composition.get_el_amt_dict().items())
        with self.allocation(material_name) as path:
            return self._publish(structure, name, operation, source, parameters,
                                 source_file, check, poscar, identifier, material_name, path)

    def _publish(self, structure, name, operation, source, parameters, source_file,
                 check, poscar, identifier, material_name, path):
        pending = path.parent / ('.pending-' + identifier)
        pending.mkdir()
        try:
            for folder in ('input', 'output', '.run/logs'):
                (pending / folder).mkdir(parents=True)
            if source_file:
                shutil.copyfile(source_file, pending / 'input' / Path(source_file).name)
            elif source.get('structure_id'):
                parent = self.entry(source['structure_id'])
                shutil.copyfile(parent / 'output/POSCAR', pending / 'input/source.POSCAR')
            structure.to(filename=str(pending / 'output/structure.json'), fmt='json')
            poscar.write_file(pending / 'output/POSCAR')
            structure.to(filename=str(pending / ('output/' + material_name + '.cif')), fmt='cif')
            # Roundtrip validates composition, cell and site order, including duplicates in species blocks.
            reread = Structure.from_file(pending / 'output/POSCAR')
            if ([site.specie.symbol for site in reread] != [site.specie.symbol for site in structure]
                    or not np.allclose(reread.lattice.matrix, structure.lattice.matrix)
                    or not np.allclose(reread.frac_coords, structure.frac_coords)):
                raise ValueError('POSCAR 回读验证失败')
            _json(pending / 'output/checks.json', check)
            inherited_style = None
            if source.get('structure_id'):
                inherited_style = self.get(source['structure_id']).get('preview_style')
            preview_style = self.preview(structure, pending / 'output/preview.png', inherited_style)
            _json(pending / 'output/sites.json', [
                {'atom_id': i + 1, 'element': str(site.specie), 'fractional': site.frac_coords.tolist()}
                for i, site in enumerate(structure)])
            files = [p for p in pending.rglob('*') if p.is_file()]
            record = {'schema_version': 2, 'structure_id': identifier, 'name': name,
                'material_name': material_name, 'run_id': path.name, 'storage_kind': 'model',
                'preview_style': preview_style,
                'state': 'initial_model', 'created_at': datetime.now(timezone.utc).isoformat(),
                'operation': operation, 'source': source, 'parameters': parameters,
                'summary': check, 'hashes': {str(p.relative_to(pending)): _hash(p) for p in files},
                'outputs': {p.name: str(path / p.relative_to(pending)) for p in files if p.parent.name == 'output'}}
            _json(pending / '.run/run.json', record)
            _json(pending / '.run/logs/operation.json', {'operation': operation, 'parameters': parameters})
            pending.rename(path)
            return record
        except Exception:
            # Only this newly allocated temporary directory is removed.
            shutil.rmtree(pending)
            raise

    @staticmethod
    def preview(structure, path, style=None):
        """Render periodic neighbors for display only; never mutate the structure."""
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from itertools import product
        from ase.data import covalent_radii, atomic_numbers
        from scipy.spatial import cKDTree

        if style and style.get('renderer') == 'scatter-cell-3d':
            return Library.scatter_preview(structure, path, style)
        elements = [site.specie.symbol for site in structure]
        radii = np.array([covalent_radii[atomic_numbers[e]] for e in elements])
        centers, neighbors, images, distances = structure.get_neighbor_list(float(2.4 * radii.max()))
        bonded = (distances > 0.3) & (distances <= 1.2 * (radii[centers] + radii[neighbors]))
        images = images[bonded].astype(int)
        active = np.flatnonzero(np.any(images != 0, axis=0)) if len(images) else np.array([], dtype=int)
        # Detect a slab only if its sites are approximately coplanar and its bond
        # network repeats along exactly two cell directions.
        xyz = structure.cart_coords
        planar = False
        if len(active) == 2:
            u, v = structure.lattice.matrix[active]
            normal = np.cross(u, v); normal /= np.linalg.norm(normal)
            planar = np.ptp(xyz @ normal) < 0.15
            if len(structure) > 12:
                planar = False
            elif planar:
                primitive = structure.get_primitive_structure()
                planar = len(primitive) == len(structure)
        if style and style.get('renderer') == 'periodic-planar':
            # Preserve explicit inherited planar style only for still-coplanar cells.
            planar = len(active) == 2 and np.ptp(xyz @ normal) < 0.15
        if not planar:
            return Library.scatter_preview(structure, path, style)
        shifts = {(0, 0, 0)}
        if planar:
            for a, b in product((-1, 0, 1), repeat=2):
                shift = [0, 0, 0]; shift[active[0]] = a; shift[active[1]] = b
                shifts.add(tuple(shift))
        else:
            shifts.update(tuple(image) for image in images)
        # Slabs show a 3x3 neighborhood. Other structures show only original
        # sites plus neighbors actually connected across the cell boundary.
        keys = {(i, (0, 0, 0)) for i in range(len(structure))}
        if planar:
            keys.update((i, shift) for shift in shifts for i in range(len(structure)))
        else:
            keys.update((int(j), tuple(image)) for j, image in zip(neighbors[bonded], images))
        keys = sorted(keys)
        points = np.array([xyz[i] + np.array(shift) @ structure.lattice.matrix for i, shift in keys])
        symbols = np.array([elements[i] for i, shift in keys])
        display_radii = np.array([radii[i] for i, shift in keys])
        pairs = cKDTree(points).query_pairs(float(2.4 * radii.max()))
        bonds = [(i, j) for i, j in pairs if 0.3 < np.linalg.norm(points[i]-points[j])
                 <= 1.2 * (display_radii[i] + display_radii[j])]
        colors = {'C': '#926747', 'H': '#dddddd', 'N': '#3066bd', 'O': '#d33a35',
                  'Ag': '#9b9da0', 'Au': '#d6a323', 'Mn': '#9a5bb5', 'Pd': '#41768d'}
        fig = plt.figure(figsize=(7, 6))
        ax = fig.add_subplot(111) if planar else fig.add_subplot(111, projection='3d')
        if planar:
            e1 = u / np.linalg.norm(u); e2 = np.cross(normal, e1)
            shown = np.column_stack((points @ e1, points @ e2))
            boundary = np.array([np.zeros(3), u, u+v, v, np.zeros(3)])
            origin = normal * float(np.mean(xyz @ normal))
            boundary = boundary + origin
            ax.plot(boundary @ e1, boundary @ e2, color='#333333', linewidth=1.2, zorder=4)
        else:
            shown = points
        for i, j in bonds:
            ax.plot(*shown[[i, j]].T, color='#a18a75', linewidth=2.8, zorder=1)
        for element in dict.fromkeys(symbols):
            subset = symbols == element
            options = {} if planar else {'depthshade': False}
            ax.scatter(*shown[subset].T, c=colors.get(element, '#4998b5'), label=element,
                       s=105 if len(points)<150 else 42, edgecolors='#555555', linewidths=0.4,
                       zorder=3, **options)
        if planar:
            ax.set_aspect('equal')
            ax.margins(0.1)
            ax.set_axis_off()
        else:
            span = np.maximum(np.ptp(points, axis=0), 1.)
            center = (points.max(axis=0)+points.min(axis=0))/2
            for k, setter in enumerate((ax.set_xlim, ax.set_ylim, ax.set_zlim)):
                setter(center[k]-span[k]*.6, center[k]+span[k]*.6)
            ax.set_box_aspect(span)
            ax.view_init(elev=28, azim=-60)
            ax.set(xlabel='x (Å)', ylabel='y (Å)', zlabel='z (Å)')
        ax.set_title('Periodic structure preview', pad=15)
        ax.legend(loc='upper right', frameon=False)
        fig.text(.5, .025, 'Periodic images are display only; lines indicate distance-based neighbors.',
                 ha='center', fontsize=8, color='#555555')
        fig.savefig(path, dpi=180, bbox_inches='tight', facecolor='white')
        plt.close(fig)
        return {'renderer': 'periodic-planar', 'projection': 'top', 'periodic_range': 1}

    @staticmethod
    def scatter_preview(structure, path, style=None):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from itertools import product
        selected = {'renderer': 'scatter-cell-3d', 'projection': '3d',
                    'elev': 30, 'azim': -60, 'figsize': [6,5], 'dpi': 150,
                    'element_colors': {'C': '#ff7f0e'}, 'default_element_color': '#1f77b4',
                    'marker_size': 45, 'show_cell': True, 'show_axes': True,
                    'limits': 'cell_and_sites', 'periodic_images': False}
        if style:
            selected.update(style)
        fig = plt.figure(figsize=selected['figsize'])
        ax = fig.add_subplot(111, projection='3d')
        coords = structure.cart_coords
        symbols = np.array([site.specie.symbol for site in structure])
        for element in dict.fromkeys(symbols):
            mask = symbols == element
            color = selected['element_colors'].get(element, selected['default_element_color'])
            ax.scatter(*coords[mask].T, label=element, s=selected['marker_size'], c=color)
        for vertex in product((0,1), repeat=3):
            for axis in range(3):
                if vertex[axis] == 0:
                    end = list(vertex); end[axis] = 1
                    line = np.array([vertex,end]) @ structure.lattice.matrix
                    ax.plot(*line.T, color='gray', linewidth=.6)
        corners = np.array(list(product((0,1), repeat=3))) @ structure.lattice.matrix
        low = np.minimum(corners.min(axis=0),coords.min(axis=0))
        high = np.maximum(corners.max(axis=0),coords.max(axis=0))
        for axis, setter in enumerate((ax.set_xlim,ax.set_ylim,ax.set_zlim)):
            setter(low[axis],high[axis])
        ax.set_box_aspect(np.maximum(high-low,1.e-3))
        ax.view_init(elev=selected['elev'],azim=selected['azim'])
        ax.set(xlabel='x (Å)',ylabel='y (Å)',zlabel='z (Å)',title='Initial geometry — not relaxed')
        ax.legend()
        fig.savefig(path,dpi=selected['dpi'],bbox_inches='tight')
        plt.close(fig)
        return selected

    @staticmethod
    def molecule_checks(structure, name):
        """Sanity-check a named isolated water model, not condensed/periodic water."""
        if ('molecule' not in name.lower() and '水分子' not in name):
            return {}
        if structure.composition.get_el_amt_dict() != {'H': 2.0, 'O': 1.0}:
            return {}
        oxygen = next(i for i, site in enumerate(structure) if site.specie.symbol == 'O')
        hydrogens = [i for i, site in enumerate(structure) if site.specie.symbol == 'H']
        lengths = [float(structure.get_distance(oxygen, h)) for h in hydrogens]
        angle = float(structure.get_angle(hydrogens[0], oxygen, hydrogens[1]))
        if not all(0.88 <= distance <= 1.08 for distance in lengths) or not 99 <= angle <= 110:
            raise ValueError(f'孤立水分子初始几何检查失败：O-H={lengths} Å，H-O-H={angle:.2f}°；请在临时位置修正，不创建正式 run。此范围仅为常规中性水分子的建模检查。')
        return {'OH_angstrom': lengths, 'HOH_degrees': angle, 'scope': 'neutral_isolated_water_initial_geometry'}

    def create_molecule(self, molecule_name, cell_angstrom, name):
        from ase.build import molecule
        from pymatgen.io.ase import AseAtomsAdaptor
        if len(cell_angstrom) != 3 or any(not np.isfinite(x) or x <= 0 for x in cell_angstrom):
            raise ValueError('必须提供三个有限正晶胞长度')
        atoms = molecule(molecule_name)
        if np.any(np.array(cell_angstrom) <= np.ptp(atoms.positions, axis=0) + 2.):
            raise ValueError('分子不能放入指定晶胞并保留足够几何边距；请指定更大晶胞')
        atoms.set_cell(cell_angstrom); atoms.center(); atoms.pbc = True
        structure = AseAtomsAdaptor.get_structure(atoms)
        checks = self.molecule_checks(structure, name + ' molecule')
        validate(structure)
        source = {'kind': 'ase_molecule', 'molecule_name': molecule_name}
        params = {'cell_angstrom': cell_angstrom, 'geometry_checks': checks}
        for p in self.records():
            record = json.loads(p.read_text())
            if record.get('name') == name and record.get('source') == source and record.get('parameters') == params:
                return self.get(record['structure_id'])
        return self.save(structure, name, 'create_molecule', source, params)

    def import_file(self, source_path, name, state='initial_model'):
        path = Path(source_path).expanduser().resolve()
        if not path.is_file() or path.stat().st_size > 20 * 1024 * 1024:
            raise ValueError('源结构不存在或超过 20 MiB')
        if state not in ('initial_model', 'optimized_unverified', 'published_structure'):
            raise ValueError('未知来源状态')
        # Snapshot before parsing, so recorded bytes and parsed structure always agree.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / path.name
            shutil.copyfile(path, snapshot)
            structure = Structure.from_file(snapshot)
            self.molecule_checks(structure, name)
            source_sha = _hash(snapshot)
            for record_path in self.records():
                old = json.loads(record_path.read_text())
                if (old.get('operation') == 'import' and old.get('name') == name
                        and old.get('source', {}).get('sha256') == source_sha
                        and old.get('source', {}).get('declared_state') == state):
                    return self.get(old['structure_id'])
            return self.save(structure, name, 'import',
                {'kind': 'local', 'path': str(path), 'sha256': _hash(snapshot), 'declared_state': state}, {}, snapshot)

    def isolated_atom(self, element, cell_angstrom, name):
        symbol = Element(element).symbol
        if len(cell_angstrom) != 3 or any(not np.isfinite(x) or x <= 0 for x in cell_angstrom):
            raise ValueError('必须指定三个有限正晶胞长度，单位 Å')
        structure = Structure(Lattice.orthorhombic(*cell_angstrom), [symbol], [[0.5]*3])
        return self.save(structure, name, 'isolated_atom', {'kind': 'parameters'},
                         {'element': symbol, 'cell_angstrom': cell_angstrom})

    def transform(self, structure_id, operation, name, repeats=None, atom_ids=None,
                  element=None, symprec=0.01):
        structure, parent = self.load(structure_id)
        params = {}
        if operation == 'supercell':
            if not repeats or len(repeats) != 3 or any(type(x) is not int or x < 1 for x in repeats):
                raise ValueError('repeats 必须是三个正整数')
            if len(structure) * int(np.prod(repeats, dtype=object)) > MAX_ATOMS:
                raise ValueError('超胞超过原子数上限')
            structure.make_supercell(repeats)
            params = {'repeats': repeats}
        elif operation in ('substitute', 'vacancy'):
            if not atom_ids or len(set(atom_ids)) != len(atom_ids) or any(type(i) is not int or not 1 <= i <= len(structure) for i in atom_ids):
                raise ValueError('atom_ids 必须是来源 POSCAR 的有效、不重复、从 1 开始的编号')
            if operation == 'substitute':
                symbol = Element(element).symbol
                for i in atom_ids:
                    structure.replace(i-1, symbol)
                params['element'] = symbol
            else:
                structure.remove_sites([i-1 for i in atom_ids])
            params['atom_ids'] = atom_ids
        elif operation in ('primitive', 'conventional'):
            if not np.isfinite(symprec) or not 0 < symprec <= 0.1:
                raise ValueError('symprec 必须在 (0, 0.1] Å')
            if structure.site_properties:
                raise ValueError('晶胞标准化可能丢失磁矩/约束等逐原子属性，本版拒绝此操作')
            analyzer = SpacegroupAnalyzer(structure, symprec=symprec)
            structure = (analyzer.get_primitive_standard_structure() if operation == 'primitive'
                         else analyzer.get_conventional_standard_structure())
            params['symprec'] = symprec
        else:
            raise ValueError('仅支持 supercell/substitute/vacancy/primitive/conventional')
        return self.save(structure, name, operation,
            {'kind': 'library', 'structure_id': structure_id, 'hashes': parent['hashes']}, params)

    def preview_only(self, structure, source, style=None):
        """Generate a disposable comparison image, never CIF/POSCAR or model runs."""
        validate(structure)
        base = Path(os.environ.get('MODELING_PREVIEW_ROOT',
            '~/.openclaw/media/modeling-previews')).expanduser().resolve()
        folder = base / ('preview-' + uuid.uuid4().hex)
        (folder / 'output').mkdir(parents=True)
        (folder / '.run/logs').mkdir(parents=True)
        target = folder / 'output/preview.png'
        selected_style = self.preview(structure, target, style)
        result = {'status': 'preview_only', 'preview_id': folder.name, 'source': source, 'preview': str(target),
                  'structure_sha256': hashlib.sha256(json.dumps(structure.as_dict(), sort_keys=True).encode()).hexdigest(),
                  'atoms_in_original_cell': len(structure), 'formula': structure.composition.formula,
                  'created_at': datetime.now(timezone.utc).isoformat(),
                  'renderer': selected_style['renderer'], 'preview_style': selected_style, 'model_created': False,
                  'cif_exported': False, 'selection_required': True,
                  'mediaUrl': str(target),
                  'delivery': {'mediaUrl': str(target), 'message': '候选结构预览，请看图选择。'},
                  'display_instruction': '必须向用户交付此图片附件，不能只写文字描述。用最终回复的独立 MEDIA:绝对路径 行，或渠道的结构化 mediaUrl 字段；MCP image 是模型视觉输入，不等于用户收到附件。'}
        _json(folder / '.run/logs/preview.json', result)
        return result

    def mp_preview(self, material_id):
        if not re.fullmatch(r'mp-[a-z0-9]+', material_id):
            raise ValueError('需要明确 MP 编号')
        with _mp_client() as client:
            structure = client.get_structure_by_material_id(material_id, conventional_unit_cell=False)
        return self.preview_only(structure, {'kind': 'materials_project', 'material_id': material_id})

    def structure_preview(self, structure_id, redraw=False):
        record = self.get(structure_id, allow_missing_preview=True)
        entry = self.entry(structure_id)
        target = entry / 'output/preview.png'
        if target.is_file() and not redraw:
            if 'output/preview.png' not in record['hashes']:
                raise ValueError('已有预览缺少哈希记录，无法校验')
            return {'status': 'preview_only', 'preview_id': None,
                    'source': {'kind': 'current_structure', 'structure_id': structure_id},
                    'preview': str(target), 'mediaUrl': str(target),
                    'preview_reused': True, 'preview_generated': False,
                    'model_created': False, 'cif_exported': False,
                    'selection_required': False,
                    'delivery': {'mediaUrl': str(target), 'message': '模型目录中的已有预览。'},
                    'display_instruction': '直接交付此已有图片附件；本轮未重新绘图。'}
        structure = Structure.from_file(entry / 'output/structure.json')
        result = self.preview_only(structure, {'kind': 'current_structure', 'structure_id': structure_id}, record.get('preview_style'))
        result.update(preview_reused=False, preview_generated=True, selection_required=False)
        return result

    @staticmethod
    def mp_search(formula, limit=10):
        if not formula.strip() or not 1 <= limit <= 50:
            raise ValueError('需要化学式，limit 为 1–50')
        with _mp_client() as client:
            docs = client.materials.summary.search(formula=formula,
                fields=['material_id', 'formula_pretty', 'symmetry', 'energy_above_hull'],
                chunk_size=limit, num_chunks=1)
            return {'candidates': [{k: v for k, v in json.loads(d.model_dump_json()).items() if k in ('material_id', 'formula_pretty', 'symmetry', 'energy_above_hull')} for d in docs],
                    'limit': limit, 'selection_required': True}

    def mp_fetch(self, material_id, name, preview_id=None, user_confirmed=False):
        if not re.fullmatch(r'mp-[a-z0-9]+', material_id):
            raise ValueError('必须明确指定 MP 编号')
        if user_confirmed is not True or not preview_id:
            return {'status': 'needs_selection', 'model_created': False,
                    'message': '先调用 materials_project_preview 展示候选图片，等待用户明确选择一个后再下载；不得把最初的下载请求当作选定。',
                    'next_action': 'preview_then_wait_for_user'}
        if not re.fullmatch(r'preview-[0-9a-f]{32}', preview_id):
            raise ValueError('无效预览编号')
        base = Path(os.environ.get('MODELING_PREVIEW_ROOT',
            '~/.openclaw/media/modeling-previews')).expanduser().resolve()
        folder = base / preview_id
        receipt = folder / '.run/logs/preview.json'
        if not receipt.is_file():
            raise ValueError('预览不存在，请重新预览')
        preview = json.loads(receipt.read_text())
        if preview.get('source') != {'kind': 'materials_project', 'material_id': material_id}:
            raise ValueError('选定编号与预览不匹配')
        if not Path(preview['preview']).is_file():
            raise ValueError('预览图片缺失，请重新预览')
        # A repeated request for the same choice returns the existing model.
        with (folder / '.run/logs/selection.lock').open('a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            completed = folder / '.run/logs/selection.json'
            if completed.exists():
                previous = json.loads(completed.read_text())
                return self.get(previous['structure_id'])
            with _mp_client() as client:
                structure = client.get_structure_by_material_id(material_id, conventional_unit_cell=False)
            if structure is None:
                raise ValueError('数据库未返回结构')
            current_hash = hashlib.sha256(json.dumps(structure.as_dict(), sort_keys=True).encode()).hexdigest()
            if current_hash != preview.get('structure_sha256'):
                raise ValueError('候选结构已变化，请重新预览并选择')
            record = self.save(structure, name, 'mp_fetch',
                {'kind': 'materials_project', 'material_id': material_id,
                 'url': 'https://next-gen.materialsproject.org/materials/' + material_id,
                 'selected_preview_id': preview_id}, {'user_confirmed': True})
            _json(completed, {'structure_id': record['structure_id'], 'material_id': material_id})
            return record


def _mp_client():
    key = os.environ.get('MP_API_KEY')
    if not key:
        key_path = Path(os.environ.get('MP_API_KEY_FILE', str(Path.home() / '.config/vasp-research-agent/mp-api-key'))).expanduser()
        if key_path.is_file():
            if key_path.stat().st_mode & 0o077:
                raise ValueError('MP 密钥文件权限必须为 600')
            key = key_path.read_text().strip()
    if not key:
        raise ValueError('未配置 MP_API_KEY 或私有密钥文件；本地建模不受影响')
    from mp_api.client import MPRester
    return MPRester(api_key=key, timeout=30, mute_progress_bars=True)
