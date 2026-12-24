import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import cohp,run
from remote import cohp_start

class CohpStartTests(unittest.TestCase):
    def test_launches_detached_worker_after_first_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,folder=cohp.create_run(root,'singlepoint','run-004')
            (run.input_dir(folder)/'POSCAR').write_text('fixture')
            with patch.object(cohp_start,'prepare',return_value={'run_id':'run-004'}),patch.object(cohp_start.project,'local_project_root',return_value=root),patch('ase.io.read',return_value=[None]*73),patch.object(cohp_start,'submit') as submit,patch.object(cohp_start.subprocess,'Popen',return_value=Mock(pid=42)) as launch:
                cohp_start.start('Ru','73-1,73-2')
                submit.assert_called_once_with('Ru','singlepoint','run-004')
                command=launch.call_args.args[0]
                self.assertIn('--first-run',command);self.assertNotIn('--second-run',command)
                self.assertTrue(launch.call_args.kwargs['start_new_session'])
                self.assertTrue((run.log_dir(folder)/'pipeline/launch.json').is_file())
    def test_invalid_pairs_do_not_prepare_or_submit(self):
        with patch.object(cohp_start,'prepare') as prepare,patch.object(cohp_start,'submit') as submit:
            with self.assertRaises(ValueError):cohp_start.start('Ru','1-1')
            prepare.assert_not_called();submit.assert_not_called()
