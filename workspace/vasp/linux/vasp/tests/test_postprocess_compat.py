"""The legacy flat postprocess names must keep working without duplicating logic."""
import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from postprocess import compat_map


class LegacyPostprocessCompatTests(unittest.TestCase):
    def test_every_legacy_name_imports_and_exposes_its_old_api(self):
        expected = {
            'bader': ('analyze', 'extract'),
            'band': ('extract',),
            'chgdiff': ('resolve_sources', 'extract'),
            'cohp': ('parse_icohplist', 'result_check_script', 'extract', 'render_results'),
            'dos': ('result_folder_name', 'reserve_result_folder', 'validate_atoms',
                    'normalize_selections', 'build_input', 'collect_requests', 'extract'),
            'elf': ('choose_slice', 'render'),
            'elf_layout': ('inspect_layout',),
            'figure_layout': ('save_figure', 'content_layout'),
            'plot_dos': ('read_series', 'sum_spd', 'energy_suffix', 'export_path', 'render'),
            'plot_band': ('plot',),
            'bader_analysis': ('atom_numbers', 'select_group', 'analyze_run', 'analyze_project'),
            'matplotlib_backend': ('render_batch',),
            'matplotlib_mcp': ('native_tool', 'resolve_run', 'render_batch', 'render_cohp'),
            'vesta_2d_runner': ('export_slice',),
            'vesta_chgdiff': ('render',),
            'vesta_chgdiff_runner': ('export_density',),
        }
        for name, api in expected.items():
            module = importlib.import_module(f'postprocess.{name}')
            for attribute in api:
                self.assertTrue(hasattr(module, attribute),
                                f'postprocess.{name} 缺少 {attribute}')

    def test_single_owner_alias_is_the_same_module_object(self):
        legacy = importlib.import_module('postprocess.chgdiff')
        current = importlib.import_module('postprocess.extractors.chgdiff')
        self.assertIs(legacy, current, '单一归属的旧名必须就是实现模块本身')
        self.assertEqual(legacy.__name__, 'postprocess.extractors.chgdiff',
                         '兼容别名不得改写实现模块的名字')

    def test_patching_the_new_path_still_affects_the_old_name(self):
        legacy = importlib.import_module('postprocess.chgdiff')
        current = importlib.import_module('postprocess.extractors.chgdiff')
        with patch.object(current, 'extract', return_value='patched') as patched:
            self.assertEqual(legacy.extract('Pd', 'run-001'), 'patched')
            self.assertTrue(patched.called)

    def test_patching_the_old_path_affects_the_implementation(self):
        legacy = importlib.import_module('postprocess.chgdiff')
        current = importlib.import_module('postprocess.extractors.chgdiff')
        with patch('postprocess.chgdiff.extract', return_value='patched-old') as patched:
            self.assertIs(current.extract, patched)
            self.assertEqual(current.extract('Pd', 'run-001'), 'patched-old')

    def test_assignment_through_the_old_name_reaches_the_implementation(self):
        legacy = importlib.import_module('postprocess.chgdiff')
        current = importlib.import_module('postprocess.extractors.chgdiff')
        original = current.extract
        try:
            legacy.extract = lambda *a, **k: 'assigned'
            self.assertIs(current.extract, legacy.extract)
            self.assertEqual(current.extract('Pd', 'run-001'), 'assigned')
        finally:
            current.extract = original
        self.assertIs(current.extract, original)

    def test_split_module_forwards_reads_and_writes(self):
        legacy = importlib.import_module('postprocess.cohp')
        extractor = importlib.import_module('postprocess.extractors.cohp')
        analysis = importlib.import_module('postprocess.analysis.cohp')
        plotter = importlib.import_module('postprocess.plotters.cohp')
        self.assertIs(legacy.extract, extractor.extract)
        self.assertIs(legacy.parse_icohplist, analysis.parse_icohplist)
        self.assertIs(legacy.render_results, plotter.render_results)
        original = extractor.extract
        try:
            with patch('postprocess.cohp.extract', return_value='patched-split'):
                self.assertIs(extractor.extract('Pd', 'run-001'), 'patched-split')
        finally:
            extractor.extract = original
        self.assertIs(extractor.extract, original)

    def test_split_module_assignment_reaches_the_owning_module(self):
        legacy = importlib.import_module('postprocess.cohp')
        extractor = importlib.import_module('postprocess.extractors.cohp')
        original = extractor.extract
        try:
            legacy.extract = lambda *a, **k: 'assigned-split'
            self.assertIs(extractor.extract, legacy.extract)
            self.assertEqual(extractor.extract('Pd', 'run-001'), 'assigned-split')
        finally:
            extractor.extract = original
        self.assertIs(extractor.extract, original)

    def test_internal_calls_use_the_patched_implementation(self):
        """A split module that calls its own helper must see the patched helper."""
        plotter = importlib.import_module('postprocess.plotters.cohp')
        legacy = importlib.import_module('postprocess.cohp')
        helper = getattr(plotter, '_render_results_native', None)
        if helper is None:
            self.skipTest('该实现没有可注入的内部调用')
        original = plotter._render_results_native
        try:
            with patch.object(plotter, '_render_results_native', return_value='inner-patched'):
                self.assertEqual(legacy._render_results_native('Pd', 'run-001'), 'inner-patched')
        finally:
            plotter._render_results_native = original

    def test_compat_map_documents_every_alias(self):
        mapping = compat_map()
        self.assertIn('chgdiff', mapping)
        self.assertEqual(mapping['chgdiff'], ['postprocess.extractors.chgdiff'])
        for name, targets in mapping.items():
            for target in targets:
                self.assertTrue(target.startswith('postprocess.'), f'{name} 目标不合法')

    def test_split_reexport_is_restored_after_nested_patches(self):
        legacy = importlib.import_module('postprocess.cohp')
        extractor = importlib.import_module('postprocess.extractors.cohp')
        plotter = importlib.import_module('postprocess.plotters.cohp')
        original = extractor.render_results
        spec = extractor.__spec__
        with patch('postprocess.cohp.render_results', return_value='outer'):
            self.assertEqual(extractor.render_results('Pd', 'run-001'), 'outer')
            with patch('postprocess.cohp.render_results', return_value='inner'):
                self.assertEqual(extractor.render_results('Pd', 'run-001'), 'inner')
            self.assertEqual(extractor.render_results('Pd', 'run-001'), 'outer')
        self.assertIs(extractor.render_results, original)
        self.assertIs(extractor.extract.__globals__['render_results'], original)
        self.assertIs(plotter.render_results, original)
        self.assertIs(extractor.__spec__, spec)


if __name__ == '__main__':
    unittest.main()
