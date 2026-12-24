"""Unified service provenance, failure isolation and automatic hand-off tests."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
sys.path[:0]=[str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from core import run
from postprocess.service import plot_run
from postprocess.plotters.plot_dos import read_series

class PlotServiceTests(unittest.TestCase):
    def setUp(self):
        # Unit tests exercise renderers locally; separate integration tests use real stdio MCP.
        from postprocess.backends.matplotlib.matplotlib_mcp import native_tool
        context=native_tool('unit-test-renderer')
        context.__enter__();self.addCleanup(context.__exit__,None,None,None)

    def folder(self, root, stage):
        folder=root/run.STAGE_DIRS[stage]/'run-001'
        run.write_manifest(folder,dict(project_id='Ru',stage=stage,run_id='run-001'))
        return folder

    def batch(self, folder, name):
        path=folder/'output/vaspkit'/name;path.mkdir(parents=True)
        log=run.log_dir(folder)/'vaspkit'/name;log.mkdir(parents=True)
        (log/'export.json').write_text(json.dumps({'source_run':'run-001','energy_reference':'E-Ef'}))
        return path

    def test_dos_signs_batch_isolation_and_preserving_replot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'dos')
            batch=self.batch(folder,'113-element-PDOS')
            (batch/'PDOS_Ru_DW.dat').write_text('#Energy s tot\n-1 1 2\n0 2 3\n1 1 2\n')
            _, curves=read_series(batch/'PDOS_Ru_DW.dat')
            np.testing.assert_equal(curves[0][1],[-1,-2,-1])
            unused=self.batch(folder,'bad-other-batch');(unused/'TDOS.dat').write_text('invalid')
            before=(batch/'PDOS_Ru_DW.dat').read_bytes()
            first=plot_run(folder,'dos',batch.name)
            self.assertEqual(first['status'],'completed')
            second=plot_run(folder,'dos',batch.name)
            self.assertNotEqual(first['artifacts'],second['artifacts'])
            self.assertEqual(before,(batch/'PDOS_Ru_DW.dat').read_bytes())
            self.assertTrue((folder/first['record']).is_file())
            self.assertFalse((folder/'logs').exists())
            with self.assertRaises(ValueError):plot_run(folder,'dos','../escape')

    def test_dos_focus_excludes_remote_peak_from_y_scale_and_keeps_full_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'dos');batch=self.batch(folder,'111-total-DOS')
            (batch/'TDOS.dat').write_text('#Energy TDOS-UP TDOS-DOWN\n-4 1000 1000\n-3 1 1\n-2 2 2\n0 1 1\n3 3 3\n4 1000 1000\n')
            result=plot_run(folder,'dos',batch.name)
            self.assertEqual(result['status'],'completed')
            self.assertEqual(len(result['artifacts']),2)
            self.assertIn('/plot-001/',result['artifacts'][0]['path'])
            record=json.loads((folder/result['record']).with_name('TDOS.json').read_text())
            focus,full=record['views']
            self.assertEqual(focus['energy_range'],[-3.,3.])
            self.assertLess(focus['y_limits'][1],4)
            self.assertGreater(full['y_limits'][1],1000)

    def test_pdos_pair_produces_overlay_and_records_both_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'dos');batch=self.batch(folder,'114-selected')
            for spin in ('UP','DW'):
                (batch/f'PDOS_SUM_{spin}.dat').write_text('#Energy s tot\n-1 1 2\n0 2 3\n1 1 2\n')
            result=plot_run(folder,'dos',batch.name)
            self.assertEqual(result['status'],'completed')
            self.assertTrue(any(a['path'].endswith('01-orbitals/orbitals-full.png') for a in result['artifacts']))
            record=json.loads((folder/result['record']).with_name('PDOS_SUM_SPIN.json').read_text())
            self.assertEqual(len(record['sources']),2)
            self.assertEqual(record['combination'],'overlay; not a sum')
            self.assertLess(record['views'][0]['y_limits'][0],0)
            self.assertGreater(record['views'][0]['y_limits'][1],0)

    def test_bad_dos_records_failure_and_keeps_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'dos');batch=self.batch(folder,'111-total-DOS')
            source=batch/'TDOS.dat';source.write_text('#Energy TDOS\n1 2\n0 1\n')
            result=plot_run(folder,'dos',batch.name)
            self.assertEqual(result['status'],'failed')
            self.assertTrue(result['data_preserved']);self.assertTrue(source.is_file())
            self.assertEqual(run.read_manifest(folder)['stage'],'dos')

    def test_band_uses_only_selected_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'band');batch=self.batch(folder,'211-band-2')
            (batch/'KLABELS').write_text('labels\nGAMMA 0\nX 1\n')
            for spin in ('UP','DW'):
                (batch/f'REFORMATTED_BAND_{spin}.dat').write_text('0 -1 1\n1 -2 2\n')
            result=plot_run(folder,'band',batch.name)
            self.assertEqual(result['status'],'completed');self.assertEqual(len(result['artifacts']),2)
            self.assertEqual(result['export_id'],'211-band-2')

    def test_elf_prepare_calls_service_with_actual_new_run(self):
        from cli.elf import action
        with patch('stages.elf.prepare',return_value={'run_id':'run-009'}), patch('postprocess.service.plot_result',return_value={'status':'completed'}) as plot:
            result=action('prepare','Ru',None)
            plot.assert_called_once_with('Ru','elf','run-009',options={'width':3200,'height':2400})
            self.assertEqual(result['plot_result']['status'],'completed')
        with patch('stages.elf.prepare',side_effect=ValueError('no source')), patch('postprocess.service.plot_result') as plot:
            self.assertIsNone(action('prepare','Ru',None));plot.assert_not_called()

    def test_elf_delegates_to_existing_layout_renderer(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.folder(Path(tmp),'elf');image=folder/'output/vesta/ELF-2D.png'
            image.parent.mkdir(parents=True);image.write_bytes(b'fixture')
            with patch('postprocess.plotters.elf.render',return_value=image) as render:
                result=plot_run(folder,'elf',options={'width':3200,'height':2400})
                render.assert_called_once_with('Ru','run-001',width=3200,height=2400)
            self.assertEqual(result['status'],'completed')
