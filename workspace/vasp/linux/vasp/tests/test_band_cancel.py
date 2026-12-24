import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import run
from remote import band_cancel as band


class BandCancelTests(unittest.TestCase):
    def exercise(self, answers, failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            _, folder=run.create_run(root,'band','run-001')
            remote='/remote/Ru/06_band/run-001'
            run.write_manifest(folder,dict(remote_directory=remote,job_id='123.sample01',pbs_name='Ru-band-run-001',status='submitted'))
            session=Mock()
            result=Mock(return_value={'cancelled_job_ids':['123.sample01']})
            if failure: result.side_effect=RuntimeError('queue unavailable')
            with patch.object(band.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(band.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(band,'_result',result),patch.object(band,'ask_delete',side_effect=answers) as ask:
                if failure:
                    with self.assertRaises(RuntimeError):band.cancel('Ru','run-001')
                    ask.assert_not_called()
                    self.assertTrue(folder.exists())
                    self.assertEqual(run.read_manifest(folder)['status'],'submitted')
                else:
                    self.assertTrue(band.cancel('Ru','run-001'))
                    if answers[-1]:self.assertFalse(folder.exists())
                    else:
                        m=run.read_manifest(folder)
                        self.assertEqual(m['status'],'cancelled')
                        self.assertIsNone(m['job_id'])
                        self.assertEqual(m['remote_directory'],None if answers[0] else remote)
                    cleanup_calls=[c for c in result.call_args_list if c.args[2]=='__BAND_REMOVED__']
                    self.assertEqual(len(cleanup_calls),int(answers[0]))
            session.close.assert_called_once()

    def test_keep_both_updates_cancelled_state(self):self.exercise([False,False])
    def test_delete_remote_only(self):self.exercise([True,False])
    def test_delete_local_only(self):self.exercise([False,True])
    def test_delete_both(self):self.exercise([True,True])
    def test_queue_failure_blocks_all_deletions(self):self.exercise([],failure=True)
    def test_invalid_run_rejected(self):
        with self.assertRaises(ValueError):band.cancel('Ru','../run-001')
