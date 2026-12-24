"""Regression tests for explicit-run, non-interactive postprocessing."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from postprocess.extractors import chgdiff
from postprocess.extractors import bader
from postprocess.extractors import dos
from core import run

POSCAR = 'C Au\n1\n5 0 0\n0 5 0\n0 0 15\nC Au\n1 1\nDirect\n0 0 .5\n.5 .5 .5\n'

class PostprocessTests(unittest.TestCase):
    def test_chgdiff_sources_legacy_and_explicit(self):
        project = {'remote_root':'/remote/Au'}
        legacy = {'layout':{'components':{'substrate':'/local/combined/run-001/substrate', 'adsorbate':'/local/combined/run-001/adsorbate'}}}
        sources = chgdiff.resolve_sources('Au','run-001',project,legacy)
        self.assertEqual(sources['substrate'], '/remote/Au/04_chgdiff/combined/run-001/substrate')
        explicit = {'components':{'substrate':{'run_id':'run-004'}, 'adsorbate':{'run_id':'run-007'}}}
        sources = chgdiff.resolve_sources('Au','run-001',project,explicit)
        self.assertTrue(sources['substrate'].endswith('/substrate/run-004'))
        with self.assertRaises(ValueError):chgdiff.resolve_sources('Au','run-001',project,{})

    def test_chgdiff_output_belongs_to_selected_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'04_chgdiff/combined/run-003'
            (root/'.run').mkdir(parents=True)
            metadata={'components':{'substrate':{'run_id':'run-004'},'adsorbate':{'run_id':'run-005'}}}
            commands=[]
            def remote(command, **kwargs):
                commands.append(command)
                return (0,'OK','') if len(commands)==1 else (0,'__CHGDIFF_OK__|4','')
            def download(remote, local):
                local.write_text('data')
                return True
            api=SimpleNamespace(header=print,ok=print,fail=print,
                run_server_exec=remote,download_file=download,
                load_project=lambda _: {'remote_root':'/remote/Au'},
                _run_manifest=lambda p,r:(root/'.run/run.json', metadata))
            with patch.object(chgdiff, '_render', return_value=True) as render:
                self.assertTrue(chgdiff.extract('Au','run-003',api))
                render.assert_called_once_with(root, api)
            self.assertTrue((root/'output/CHGDIFF.vasp').is_file())
            report=json.loads((root/'.run/logs/chgdiff-extract.json').read_text())
            self.assertTrue(report['source_runs']['adsorbate'].endswith('run-005'))
            with patch.object(chgdiff, '_render', return_value=True):
                self.assertTrue(chgdiff.extract('Au','run-003',api))

    def test_bader_atom_mapping_and_missing_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'POSCAR').write_text(POSCAR)
            (root/'ZVAL').write_text('ZVAL = 4.0\nZVAL = 11.0\n')
            (root/'ACF').write_text('1 0 0 0 4.2 0 1\n2 0 0 0 10.8 0 1\n')
            rows=bader.analyze(root/'ACF',root/'POSCAR',root/'ZVAL')
            self.assertAlmostEqual(rows[0]['electron_gain'],.2)
            (root/'ACF').write_text('2 0 0 0 4.2 0 1\n')
            with self.assertRaises(ValueError):bader.analyze(root/'ACF',root/'POSCAR',root/'ZVAL')
            api=SimpleNamespace(load_project=lambda _: {'remote_root':'/remote/Au'},
                header=print,step=print,ok=print,warn=print,fail=print,
                run_server_exec=lambda *a,**k:(0,'OK',''),download_file=lambda *a:False)
            with patch('core.project.validate'), patch('core.project.local_project_root',return_value=root), patch('builtins.input',side_effect=AssertionError('interactive')):
                with self.assertRaisesRegex(RuntimeError,'必需结果'):bader.extract('Au','run-002','run-001',api)
            m=run.read_manifest(root/'03_bader/run-002')
            self.assertEqual(m['status'],'incomplete')
            self.assertIn('ACF.dat',m['missing_files'])

    def test_dos_explicit_run_never_asks(self):
        api=SimpleNamespace(_read_manifest=lambda p,r: (Path('/tmp/.run/run.json'),{}),fail=lambda _:None)
        with patch('builtins.input',side_effect=AssertionError('interactive')):
            self.assertFalse(dos.extract('Au','run-002',[('111',[])],api))
            with self.assertRaises(ValueError):dos.extract('Au','run-002',[('114',[])],api)

    def test_band_nonspin_and_export_provenance(self):
        from postprocess.plotters.plot_band import plot
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); export=root/'output/vaspkit/211-band-2';export.mkdir(parents=True)
            run.write_manifest(root,{'run_id':'run-008','project_id':'Pd','system_title':'Pd-Graphdiyne'})
            (export/'KLABELS').write_text('labels\nGAMMA 0\nX 1\n')
            for suffix, spin in [('', 'non-spin-polarized'),('_UP','up'),('_DW','down')]:
                src=export/('REFORMATTED_BAND'+suffix+'.dat');src.write_text('0 -1 1\n1 -2 2\n')
                image=root/('band'+suffix+'.png');log=root/('band'+suffix+'.json')
                plot(src,image,log)
                report=json.loads(log.read_text())
                self.assertEqual(report['spin'],spin)
                self.assertEqual(report['project_name'],'Pd-Graphdiyne')
                self.assertEqual(report['export_batch'],'211-band-2')
                self.assertEqual(report['source_run'],'run-008')
                self.assertGreater(image.stat().st_size,0)
