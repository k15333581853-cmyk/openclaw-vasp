import contextlib,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
from remote import cohp_inventory

class CohpInventoryTests(unittest.TestCase):
    def test_latest_converged_source_and_union_numbering(self):
        with tempfile.TemporaryDirectory() as remote_tmp,tempfile.TemporaryDirectory() as local_tmp:
            remote=Path(remote_tmp);local=Path(local_tmp)
            for rid in ['run-001','run-002','run-003']:
                p=remote/'01_opt'/rid;p.mkdir(parents=True)
                for n in ['CONTCAR','POTCAR','OUTCAR','runvasp.pbs']:(p/n).write_text('input')
                (p/'OUTCAR').write_text('reached required accuracy\nGeneral timing and accounting')
            (remote/'01_opt/run-003/OUTCAR').write_text('General timing and accounting')
            (remote/'08_cohp/01_singlepoint/run-007').mkdir(parents=True)
            (local/'08_cohp/01_singlepoint/run-009').mkdir(parents=True)
            def execute(session,script,marker):
                output=io.StringIO()
                with contextlib.redirect_stdout(output):exec(script,{})
                return json.loads(output.getvalue().split(marker)[1])
            with patch.object(cohp_inventory,'run_python',side_effect=execute):
                self.assertEqual(cohp_inventory.resolve(None,str(remote),local,'singlepoint'),('run-002','run-010'))
                with self.assertRaisesRegex(ValueError,'不能覆盖'):cohp_inventory.resolve(None,str(remote),local,'singlepoint',run_id='run-007')
