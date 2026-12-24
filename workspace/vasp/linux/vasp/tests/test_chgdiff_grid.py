import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import run
from cli.chgdiff import expected_grid


class ChgdiffGridTests(unittest.TestCase):
    def test_pinned_source_grid_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'04_chgdiff/combined/run-001'
            out=root/'01_opt/run-002/output/OUTCAR';out.parent.mkdir(parents=True)
            out.write_text(' NGXF = 216 NGYF = 216 NGZF = 160\n')
            m={'dependencies':['01_opt/run-002']}
            run.write_manifest(folder,m)
            with patch('core.project.local_project_root',return_value=root),patch('core.project.local_chgdiff_run_dir',return_value=folder):
                self.assertEqual(expected_grid('Pd','run-001'),(216,216,160))
                m['fft_grid_source']={'sha256':run.sha256(out)};run.write_manifest(folder,m)
                out.write_text(' NGXF = 100 NGYF = 100 NGZF = 100\n')
                with self.assertRaisesRegex(ValueError,'已变更'):expected_grid('Pd','run-001')
                m={'dependencies':[]};run.write_manifest(folder,m)
                with self.assertRaisesRegex(ValueError,'唯一明确'):expected_grid('Pd','run-001')
