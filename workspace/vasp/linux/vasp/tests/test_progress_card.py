"""Progress snapshots and cards; fixtures only, no job submission or live RPC."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.progress_card import build_opt_card
from remote.query_status import parse_progress, status_script


class ProgressCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        (self.folder/'output').mkdir()
        self.info = dict(project='P', stage='opt', run='run-001', component=None,
                         paths=dict(local=str(self.folder), remote='/remote/P/01_opt/run-001'),
                         refresh_status='completed', calculation=dict(status='running', job_id='123.master',
                         verified=True, freshness='current', normal_end=False, converged=False,
                         checked_at='2026-10-25T14:50:26+00:00'),
                         remote_snapshot=dict(progress=dict(completed_ionic_steps=61, ionic_step=62,
                         electronic_algorithm='RMM', electronic_iteration=4, last_ionic_free_energy_ev=-617.18394)))

    def test_distinguishes_ionic_and_electronic_iterations(self):
        data = parse_progress(' 61 F= -.61718394E+03 E0= -.61718000E+03 d E = -.01\nRMM: 4 -.6172E+03 .001\n',
                              'Iteration    62( 4)')
        self.assertEqual(data['completed_ionic_steps'], 61)
        self.assertEqual(data['ionic_step'], 62)
        self.assertEqual(data['electronic_iteration'], 4)
        self.assertAlmostEqual(data['last_ionic_free_energy_ev'], -617.18394)

    def test_large_electronic_count_is_not_ionic_count(self):
        data = parse_progress('DAV: 127 -123 .01\n', 'Iteration    1( 127)')
        self.assertIsNone(data['completed_ionic_steps'])
        self.assertEqual(data['ionic_step'], 1)
        self.assertEqual(data['electronic_iteration'], 127)

    def test_ionic_summary_following_electronics_does_not_advance(self):
        data = parse_progress('RMM: 19 -123 .01\n 8 F= -123 E0= -122 d E = 0\n', '')
        self.assertEqual(data['ionic_step'], 8)
        self.assertEqual(data['completed_ionic_steps'], 8)
        self.assertEqual(data['electronic_iteration'], 19)

    def test_missing_data_never_invents_a_counter(self):
        data = parse_progress('', '')
        self.assertIsNone(data['ionic_step'])
        self.assertIsNone(data['electronic_iteration'])

    def test_stdout_fallback(self):
        data = parse_progress('', '', ' 2 F= -12 E0= -12 d E = 0\n')
        self.assertEqual(data['source'], 'vasp.out')
        self.assertEqual(data['completed_ionic_steps'], 2)

    def test_generated_remote_script_reads_fixture_without_writes(self):
        (self.folder/'OSZICAR').write_text(' 61 F= -617.18 E0= -617 d E = 0\nRMM: 4 -617 .01\n')
        (self.folder/'OUTCAR').write_text('Iteration 62( 4)')
        before = {p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}
        capture = io.StringIO()
        qstat = f'Job Id: 123.master\n job_state = R\n Variable_List = PBS_O_WORKDIR={self.folder}\n'
        with patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=qstat)), contextlib.redirect_stdout(capture):
            exec(compile(status_script(str(self.folder), 'opt', job_id='123.master'), '<fixture>', 'exec'), {})
        result = json.loads(capture.getvalue().split('__QUERY_STATUS__')[1])
        self.assertEqual(result['queue_state'], 'R')
        self.assertEqual(result['progress']['ionic_step'], 62)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()})

    def test_running_card_preserves_original_layout_and_unfinished_final_step(self):
        card = build_opt_card(self.info)
        self.assertEqual(len(card['plan']), 5)
        self.assertEqual(sum(x['status'] == 'completed' for x in card['plan']), 4)
        self.assertEqual(card['plan'][-1]['status'], 'pending')
        self.assertFalse(card['calculation_complete'])
        self.assertEqual(card['checked_at'], '2026-10-25T14:50:26+00:00')
        self.assertIn('已完成 61 个离子步', card['markdown'])
        self.assertIn('RMM 电子迭代 4', card['markdown'])
        self.assertIn('最近离子步能量 -617.183940 eV', card['markdown'])
        self.assertNotIn('尚未确认离子收敛', card['markdown'])
        self.assertIn('- [ ] 等待离子收敛', card['markdown'])
        self.assertNotIn('能量单调下降', card['markdown'])

    def test_refresh_failure_never_relabels_old_progress_as_current(self):
        self.info['refresh_status'] = 'failed'
        self.info['calculation'].update(verified=False, freshness='unavailable')
        card = build_opt_card(self.info)
        self.assertEqual(card['calculation_status'], 'unknown')
        self.assertIsNone(card['progress'])
        self.assertNotIn('**61**', card['markdown'])

    def test_completion_requires_verified_convergence_and_local_archives(self):
        self.info['calculation'].update(status='completed', normal_end=True, converged=True)
        self.assertFalse(build_opt_card(self.info)['calculation_complete'])
        for name in ('OUTCAR', 'CONTCAR'):
            (self.folder/'output'/name).write_text('fixture')
        self.assertTrue(build_opt_card(self.info)['calculation_complete'])
        self.info['calculation']['converged'] = False
        self.assertFalse(build_opt_card(self.info)['calculation_complete'])

    def test_unconverged_card_does_not_mark_convergence_done(self):
        self.info['calculation'].update(status='unconverged', normal_end=True)
        card = build_opt_card(self.info)
        self.assertIn('未达到离子收敛', card['markdown'])
        self.assertIn('- [ ] 等待离子收敛', card['markdown'])


if __name__ == '__main__':
    unittest.main()
