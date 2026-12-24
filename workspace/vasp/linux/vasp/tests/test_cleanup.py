"""受控删除:先查队列再动手,默认归档可逆,清除必须带清单确认。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from core import project, query
from remote import cleanup


def check_result(**overrides):
    result = dict(available=True, checked_at='2026-11-03T12:00:00+00:00',
                  path='/remote/P/01_opt/run-001', exists=True, symlink_free=True,
                  inventory=dict(exists=True, files=2, bytes=10, dirs=1, newest_mtime=0.0),
                  pbs_jobs=[], bare_processes=[],
                  write_activity=dict(sampled_seconds=2, newest_mtime_first=0.0,
                                      newest_mtime_second=0.0, changed=False))
    result.update(overrides)
    return result


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(project, 'WORKSPACES_ROOT', self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        base = self.root/'P'; base.mkdir()
        (base/'project.json').write_text(json.dumps(dict(
            project_id='P', system_title='P', remote_root='/remote/P')))

    def fixture(self, stage='opt', component=None, rid='run-001', **extra):
        relative = query._relative(stage, rid, component)
        folder = self.root/'P'/relative
        (folder/'.run/logs').mkdir(parents=True)
        (folder/'output').mkdir(); (folder/'input').mkdir()
        (folder/'input'/'POSCAR').write_text('fixture')
        metadata = dict(project_id='P', stage=stage, component=component, run_id=rid,
                        status='completed', job_id=None,
                        remote_directory='/remote/P/'+str(relative))
        metadata.update(extra)
        (folder/'.run/run.json').write_text(json.dumps(metadata))
        return folder

    def remote(self, check=None, action=None):
        def fake(script, marker, timeout=180):
            if marker == '__CLEANUP_CHECK__':
                return check if check is not None else check_result()
            return action if action is not None else dict(action='archived')
        return patch.object(cleanup, '_remote_call', fake)

    def test_archive_moves_run_and_leaves_record(self):
        folder = self.fixture()
        with self.remote():
            receipt = cleanup.delete_run('P', 'opt', 'run-001')
        self.assertEqual(receipt['status'], 'archived')
        self.assertFalse(folder.exists())
        archived = self.root/'P'/'99_archive'/receipt['archive_id']
        self.assertTrue(archived.is_dir())
        self.assertTrue((archived/'.run/logs/deletion.json').is_file())
        self.assertTrue((archived/'.run/stop.json').is_file())
        record = self.root/'P'/'.run/logs/deletions.jsonl'
        self.assertTrue(record.is_file())
        entry = json.loads(record.read_text().splitlines()[0])
        self.assertEqual(entry['action'], 'archive')
        self.assertEqual(entry['run'], 'run-001')

    def test_archive_is_blocked_while_pbs_job_holds_the_directory(self):
        folder = self.fixture()
        busy = check_result(pbs_jobs=[dict(job_id='902717.sample01', queue_state='R')])
        with self.remote(check=busy):
            receipt = cleanup.delete_run('P', 'opt', 'run-001')
        self.assertEqual(receipt['status'], 'blocked')
        self.assertIn('PBS', receipt['blocked_reason'])
        self.assertTrue(folder.exists())

    def test_archive_is_blocked_by_bare_process_in_the_directory(self):
        folder = self.fixture()
        busy = check_result(bare_processes=[dict(pid=1234, cwd='/remote/P/01_opt/run-001', cmd='vasp_std')])
        with self.remote(check=busy):
            receipt = cleanup.delete_run('P', 'opt', 'run-001')
        self.assertEqual(receipt['status'], 'blocked')
        self.assertTrue(folder.exists())

    def test_archive_is_blocked_when_downstream_run_depends_on_it(self):
        folder = self.fixture()
        self.fixture('static', dependencies=['01_opt/run-001'])
        with self.remote():
            receipt = cleanup.delete_run('P', 'opt', 'run-001')
        self.assertEqual(receipt['status'], 'blocked')
        self.assertTrue(folder.exists())
        self.assertEqual(receipt['checks']['downstream_dependents'][0]['run'], 'run-001')

    def test_existing_results_need_force_results(self):
        folder = self.fixture()
        (folder/'output'/'OUTCAR').write_text('General timing and accounting')
        with self.remote():
            blocked = cleanup.delete_run('P', 'opt', 'run-001')
            forced = cleanup.delete_run('P', 'opt', 'run-001', force_results=True)
        self.assertEqual(blocked['status'], 'blocked')
        self.assertIn('force_results', blocked['blocked_reason'])
        self.assertEqual(forced['status'], 'archived')

    def test_dry_run_lists_files_without_touching_anything(self):
        folder = self.fixture()
        with self.remote():
            receipt = cleanup.delete_run('P', 'opt', 'run-001', dry_run=True)
        self.assertEqual(receipt['status'], 'planned')
        self.assertTrue(receipt['token'])
        self.assertEqual(receipt['inventory']['files'], 2)
        self.assertTrue(folder.exists())

    def test_purge_needs_the_listed_token(self):
        folder = self.fixture()
        with self.remote():
            cleanup.delete_run('P', 'opt', 'run-001')
        with self.remote(action=dict(action='purged')):
            planned = cleanup.delete_run('P', mode='purge', archive_id=receipt_id(folder), dry_run=True)
            wrong = cleanup.delete_run('P', mode='purge', archive_id=planned['archive_id'], confirm='deadbeef')
            right = cleanup.delete_run('P', mode='purge', archive_id=planned['archive_id'],
                                       confirm=planned['token'])
        self.assertEqual(wrong['status'], 'blocked')
        self.assertEqual(right['status'], 'purged')
        self.assertFalse((self.root/'P'/'99_archive'/planned['archive_id']).exists())
        record = (self.root/'P'/'.run/logs/deletions.jsonl').read_text().splitlines()
        self.assertEqual(json.loads(record[-1])['action'], 'purge')

    def test_symlink_inside_the_run_is_refused(self):
        folder = self.fixture()
        (folder/'input'/'link').symlink_to('/etc/hosts')
        with self.remote():
            with self.assertRaises(ValueError) as caught:
                cleanup.delete_run('P', 'opt', 'run-001')
        self.assertIn('符号链接', str(caught.exception))
        self.assertTrue(folder.exists())

    def test_missing_remote_directory_still_archives_locally(self):
        folder = self.fixture()
        with self.remote(action=dict(action='missing')):
            receipt = cleanup.delete_run('P', 'opt', 'run-001')
        self.assertEqual(receipt['status'], 'archived')
        self.assertFalse(folder.exists())
        self.assertTrue(any('远端目录不存在' in w for w in receipt['warnings']))


def receipt_id(folder):
    for archived in (Path(folder).parent.parent/'99_archive').iterdir():
        return archived.name
    raise AssertionError('没有归档目录')


if __name__ == '__main__':
    unittest.main()
