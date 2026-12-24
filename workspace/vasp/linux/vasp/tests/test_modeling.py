"""Model geometry, provenance and transport tests; no live calculations."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from core.modeling import Library
    from pymatgen.core import Structure, Lattice
except ModuleNotFoundError as error:
    raise unittest.SkipTest('建模测试需使用 linux/mcp/modeling/.venv：' + str(error))


class ModelingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib = Library(Path(self.temp.name) / 'library')

    def atom(self):
        return self.lib.isolated_atom('Pd', [20., 20., 20.], 'Pd atom')

    def test_atom_exports_roundtrip_and_layout(self):
        record = self.atom()
        path = self.lib.entry(record['structure_id'])
        self.assertEqual({p.name for p in path.iterdir()}, {'input', 'output', '.run'})
        model = Structure.from_file(path / 'output/POSCAR')
        self.assertEqual(len(model), 1)
        self.assertEqual(model.frac_coords.tolist(), [[.5, .5, .5]])
        self.assertEqual(model.lattice.abc, (20, 20, 20))
        self.assertGreater((path / 'output/preview.png').stat().st_size, 1000)
        self.assertEqual(self.lib.get(record['structure_id']), record)

    def test_supercell_and_nonmutation(self):
        source = self.atom()
        result = self.lib.transform(source['structure_id'], 'supercell', 'supercell', repeats=[2, 3, 1])
        model, _ = self.lib.load(result['structure_id'])
        self.assertEqual(len(model), 6)
        self.assertEqual(model.lattice.abc, (40, 60, 20))
        self.assertEqual(self.lib.get(source['structure_id']), source)

    def test_substitution_site_order_and_vacancy(self):
        source = self.lib.save(Structure(Lattice.cubic(10), ['C', 'C', 'C'],
            [[0,0,0], [.2,.2,.2], [.4,.4,.4]]), 'carbon', 'fixture', {}, {})
        result = self.lib.transform(source['structure_id'], 'substitute', 'N', atom_ids=[2], element='N')
        model, _ = self.lib.load(result['structure_id'])
        self.assertEqual([str(s.specie) for s in model], ['C','N','C'])
        result2 = self.lib.transform(result['structure_id'], 'vacancy', 'vacancy', atom_ids=[1])
        model2, _ = self.lib.load(result2['structure_id'])
        self.assertEqual([str(s.specie) for s in model2], ['N','C'])

    def test_import_snapshot_and_search(self):
        record = self.atom()
        result = self.lib.import_file(record['outputs']['POSCAR'], 'my reference', 'published_structure')
        self.assertEqual(result['source']['declared_state'], 'published_structure')
        self.assertEqual(len(self.lib.search('my reference')['structures']), 1)
        self.lib.get(result['structure_id'])

    def test_cell_conversions(self):
        structure = Structure.from_spacegroup('Fm-3m', Lattice.cubic(4), ['Cu'], [[0,0,0]])
        source = self.lib.save(structure, 'Cu', 'fixture', {}, {})
        primitive = self.lib.transform(source['structure_id'], 'primitive', 'primitive')
        self.assertEqual(primitive['summary']['atoms'], 1)
        conventional = self.lib.transform(primitive['structure_id'], 'conventional', 'conventional')
        self.assertEqual(conventional['summary']['atoms'], 4)

    def test_invalid_and_empty_operations_do_not_publish(self):
        record = self.atom()
        for ids in ([0], [2], [1,1]):
            with self.assertRaises(ValueError):
                self.lib.transform(record['structure_id'], 'vacancy', 'bad', atom_ids=ids)
        with self.assertRaises(ValueError):
            self.lib.transform(record['structure_id'], 'vacancy', 'empty', atom_ids=[1])
        with self.assertRaises(ValueError):
            self.lib.transform(record['structure_id'], 'supercell', 'huge', repeats=[100,100,100])
        self.assertEqual(len(self.lib.search()['structures']), 1)

    def test_overlap_disorder_and_small_box_rejected(self):
        bad = Structure(Lattice.cubic(5), ['C', 'C'], [[0,0,0], [0,0,0]])
        with self.assertRaises(ValueError):
            self.lib.save(bad, 'bad', 'fixture', {}, {})
        with self.assertRaises(ValueError):
            self.lib.isolated_atom('Pd', [.1, 10, 10], 'small')
        bad = Structure(Lattice.cubic(5), [{'Cu':.5, 'Zn':.5}], [[0,0,0]])
        with self.assertRaises(ValueError):
            self.lib.save(bad, 'disordered', 'fixture', {}, {})
        self.assertEqual(list(self.lib.root.glob('*/run-*')), [])

    def test_tamper_detected_and_path_traversal_rejected(self):
        record = self.atom()
        Path(record['outputs']['POSCAR']).write_text('tampered')
        with self.assertRaises(ValueError):
            self.lib.load(record['structure_id'])
        with self.assertRaises(ValueError):
            self.lib.get('../../outside')

    def test_separate_collections_are_discoverable(self):
        first = Library(self.lib.root / 'collections' / '常用' / 'models')
        second = Library(self.lib.root / 'collections' / '收集' / 'models')
        a = first.isolated_atom('Pd', [20,20,20], '常用/Pd')
        b = second.isolated_atom('Cu', [20,20,20], '收集/Cu')
        self.assertEqual(self.lib.get(a['structure_id']), a)
        self.assertEqual(self.lib.get(b['structure_id']), b)
        self.assertEqual(len(self.lib.search()['structures']), 2)
        self.assertEqual(len(self.lib.search('常用')['structures']), 1)
        model, _ = self.lib.load(a['structure_id'])
        self.assertEqual(str(model[0].specie), 'Pd')

    def test_oxidation_states_preserved_in_json_not_poscar(self):
        structure = Structure(Lattice.cubic(5), ['Na+', 'Cl-'], [[0,0,0],[.5,.5,.5]])
        record = self.lib.save(structure, 'salt', 'fixture', {}, {})
        model, _ = self.lib.load(record['structure_id'])
        self.assertEqual(str(model[0].specie), 'Na+')
        poscar = Structure.from_file(record['outputs']['POSCAR'])
        self.assertEqual(str(poscar[0].specie), 'Na')
        self.assertTrue(record['summary']['export_notes'])

    def test_private_mp_key_file_loading(self):
        from core.modeling.service import _mp_client
        keyfile = Path(self.temp.name) / 'key'
        keyfile.write_text('test-key-value')
        keyfile.chmod(0o600)
        with patch.dict(os.environ, {'MP_API_KEY_FILE': str(keyfile)}, clear=True):
            with patch('mp_api.client.MPRester') as client:
                _mp_client()
                self.assertEqual(client.call_args.kwargs['api_key'], 'test-key-value')
            keyfile.chmod(0o644)
            with self.assertRaisesRegex(ValueError, '600'):
                _mp_client()

    def test_material_runs_append_without_overwrite(self):
        first = self.lib.isolated_atom('Pd', [20,20,20], 'Pd-atom')
        second = self.lib.isolated_atom('Pd', [22,22,22], 'Pd-atom')
        self.assertEqual(self.lib.entry(first['structure_id']), self.lib.root / 'Pd-atom/run-001')
        self.assertEqual(self.lib.entry(second['structure_id']), self.lib.root / 'Pd-atom/run-002')
        self.assertTrue((self.lib.root / 'Pd-atom/run-001/output/Pd-atom.cif').is_file())
        self.assertEqual(self.lib.get(first['structure_id']), first)
        transformed = self.lib.transform(first['structure_id'], 'substitute', 'Ag-atom', atom_ids=[1], element='Ag')
        snapshot = self.lib.entry(transformed['structure_id']) / 'input/source.POSCAR'
        self.assertEqual(snapshot.read_bytes(), Path(first['outputs']['POSCAR']).read_bytes())

    def test_preview_does_not_create_models_or_export_cif(self):
        structure = Structure(Lattice.hexagonal(2.46, 15), ['C','C'], [[0,0,.5],[1/3,2/3,.5]])
        before = structure.as_dict()
        target = Path(self.temp.name) / 'previews'
        with patch.dict(os.environ, {'MODELING_PREVIEW_ROOT': str(target)}):
            result = self.lib.preview_only(structure, {'material_id': 'mp-test'})
        self.assertEqual(result['status'], 'preview_only')
        self.assertTrue(Path(result['preview']).is_file())
        self.assertEqual(result['mediaUrl'], result['preview'])
        self.assertEqual(result['delivery']['mediaUrl'], result['preview'])
        self.assertEqual(structure.as_dict(), before)
        self.assertEqual(list(target.rglob('*.cif')), [])
        self.assertEqual(list(target.rglob('POSCAR')), [])
        self.assertFalse(self.lib.root.exists())

    def test_existing_preview_reused_without_rendering(self):
        record = self.atom()
        with patch.object(self.lib, 'preview_only', side_effect=AssertionError('unexpected redraw')):
            result = self.lib.structure_preview(record['structure_id'])
        self.assertEqual(result['preview'], record['outputs']['preview.png'])
        self.assertTrue(result['preview_reused'])
        self.assertFalse(result['preview_generated'])

    def test_missing_preview_generated_without_new_model(self):
        record = self.atom()
        Path(record['outputs']['preview.png']).unlink()
        with patch.dict(os.environ, {'MODELING_PREVIEW_ROOT': str(Path(self.temp.name) / 'previews')}):
            result = self.lib.structure_preview(record['structure_id'])
        self.assertTrue(result['preview_generated'])
        self.assertTrue(Path(result['preview']).is_file())
        self.assertEqual(len(list(self.lib.root.glob('*/run-*'))), 1)

    def test_preview_reuse_rejects_tampered_structure(self):
        record = self.atom()
        Path(record['outputs']['POSCAR']).write_text('tampered')
        with self.assertRaises(ValueError):
            self.lib.structure_preview(record['structure_id'])

    def test_standard_water_publishes_once_after_geometry_check(self):
        first = self.lib.create_molecule('H2O', [12,12,12], 'H2O-molecule')
        second = self.lib.create_molecule('H2O', [12,12,12], 'H2O-molecule')
        self.assertEqual(first['structure_id'], second['structure_id'])
        self.assertEqual(len(list(self.lib.root.glob('*/run-*'))), 1)
        checks = first['parameters']['geometry_checks']
        self.assertTrue(99 < checks['HOH_degrees'] < 110)
        self.assertEqual(first['summary']['atoms'], 3)

    def test_incorrect_water_drafts_are_not_published(self):
        import math
        for angle in (180, 75):
            theta = math.radians(angle)
            draft = Structure(Lattice.cubic(10), ['O','H','H'],
                              [[5,5,5],[5.96,5,5],
                               [5+.96*math.cos(theta),5+.96*math.sin(theta),5]], coords_are_cartesian=True)
            path = Path(self.temp.name) / 'water.cif'
            draft.to(filename=str(path), fmt='cif')
            with self.assertRaisesRegex(ValueError, '几何检查失败'):
                self.lib.import_file(str(path), 'H2O-molecule')
            self.assertFalse(self.lib.root.exists())

    def test_identical_import_reuses_published_model(self):
        source = Path(self.temp.name) / 'carbon.cif'
        Structure(Lattice.cubic(10), ['C'], [[.5,.5,.5]]).to(filename=str(source), fmt='cif')
        first = self.lib.import_file(str(source), 'carbon')
        second = self.lib.import_file(str(source), 'carbon')
        self.assertEqual(first['structure_id'], second['structure_id'])

    def test_derivative_inherits_source_preview_style(self):
        original = self.lib.isolated_atom('Pd', [20,20,20], 'Pd-style')
        record_path = self.lib.entry(original['structure_id']) / '.run/run.json'
        original['preview_style']['elev'] = 42
        original['preview_style']['azim'] = -33
        record_path.write_text(json.dumps(original))
        result = self.lib.transform(original['structure_id'], 'substitute', 'Pt-style', atom_ids=[1], element='Pt')
        self.assertEqual(result['preview_style'], original['preview_style'])
        self.assertEqual(result['preview_style']['projection'], '3d')

    def test_only_2d_primitive_auto_uses_top_view(self):
        structure = Structure(Lattice.hexagonal(2.46, 15), ['C','C'], [[0,0,.5],[1/3,2/3,.5]])
        path = Path(self.temp.name) / 'primitive.png'
        before = structure.as_dict()
        style = self.lib.preview(structure, path)
        self.assertEqual(style['renderer'], 'periodic-planar')
        supercell = structure.copy(); supercell.make_supercell([2,2,1])
        style = self.lib.preview(supercell, Path(self.temp.name)/'supercell.png')
        self.assertEqual(style['renderer'], 'scatter-cell-3d')
        self.assertEqual(before, structure.as_dict())

    def test_mp_preview_selection_gate_and_idempotency(self):
        from core.modeling.service import _mp_client
        with patch.dict(os.environ, {'MP_API_KEY_FILE': str(Path(self.temp.name) / 'missing-key')}, clear=True):
            with self.assertRaisesRegex(ValueError, 'MP_API_KEY'):
                _mp_client()
        with patch('core.modeling.service._mp_client') as client:
            result = self.lib.mp_fetch('mp-149', 'silicon')
            self.assertEqual(result['status'], 'needs_selection')
            client.assert_not_called()
        self.assertFalse(self.lib.root.exists())
        class Client:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def get_structure_by_material_id(self, *args, **kwargs):
                return Structure(Lattice.cubic(5), ['Si'], [[0,0,0]])
        with patch.dict(os.environ, {'MODELING_PREVIEW_ROOT': str(Path(self.temp.name)/'previews')}):
            with patch('core.modeling.service._mp_client', return_value=Client()):
                preview = self.lib.mp_preview('mp-149')
                self.assertFalse(self.lib.root.exists())
                blocked = self.lib.mp_fetch('mp-149', 'silicon', preview['preview_id'])
                self.assertEqual(blocked['status'], 'needs_selection')
                with self.assertRaisesRegex(ValueError, '不匹配'):
                    self.lib.mp_fetch('mp-13', 'wrong', preview['preview_id'], True)
                record = self.lib.mp_fetch('mp-149', 'silicon', preview['preview_id'], True)
                repeated = self.lib.mp_fetch('mp-149', 'silicon', preview['preview_id'], True)
                self.assertEqual(record['structure_id'], repeated['structure_id'])
                self.assertEqual(len(list(self.lib.root.glob('*/run-*'))), 1)
                self.assertEqual(record['source']['selected_preview_id'], preview['preview_id'])


if __name__ == '__main__':
    unittest.main()
