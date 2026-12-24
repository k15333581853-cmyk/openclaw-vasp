"""Automatic Band discovery checks real readiness and both sides' occupied IDs."""
import contextlib,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from stages import band
from remote import band_inventory

class InventoryTests(unittest.TestCase):
    def test_numbering_uses_maximum_on_both_sides_without_reusing_holes(self):
        self.assertEqual(band.next_band_run(['run-001','run-003'],['run-002','run-007']),'run-008')
        self.assertEqual(band.next_band_run([],[]),'run-001')

    def test_remote_scan_excludes_incomplete_sources_and_counts_remote_only_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for rid in ['run-001','run-002','run-003']:
                p=root/'02_static'/rid;p.mkdir(parents=True)
                for name in ['POSCAR','POTCAR','INCAR','CHGCAR','OUTCAR','runvasp.pbs']:(p/name).write_text('input')
            (root/'02_static/run-001/OUTCAR').write_text('aborting loop because EDIFF is reached\nGeneral timing and accounting')
            (root/'02_static/run-003/OUTCAR').write_text('aborting loop because EDIFF is reached\nGeneral timing and accounting')
            (root/'02_static/run-003/CHGCAR').unlink()
            (root/'06_band/run-001').mkdir(parents=True);(root/'06_band/run-005').write_text('occupied')
            def execute(session,script,marker):
                output=io.StringIO()
                with contextlib.redirect_stdout(output):exec(script,{})
                return json.loads(output.getvalue().split(marker)[1])
            with patch.object(band_inventory,'run_python',side_effect=execute):result=band_inventory.scan(None,str(root))
            self.assertEqual(result,{'completed_static_runs':['run-001'],'band_runs':['run-001','run-005']})

    def test_automatic_source_may_exist_only_on_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);session=Mock()
            with patch.object(band.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(band.project,'local_project_root',return_value=root),patch('server_sync.JumpSession',return_value=session),patch('server_sync.load_config',return_value={}),patch.object(band,'scan',return_value={'completed_static_runs':['run-001','run-003'],'band_runs':['run-005']}),patch.object(band,'_result',side_effect=RuntimeError('stop before allocation')) as check:
                with self.assertRaisesRegex(RuntimeError,'stop before allocation'):band.prepare('Ru')
            self.assertIn('/remote/Ru/02_static/run-003',check.call_args.args[1])
            self.assertFalse((root/'06_band').exists())
