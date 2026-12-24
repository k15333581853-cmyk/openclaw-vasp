"""Unified queries remain read-only and never confuse calculation and rendering."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core import project, query
from remote.query_status import classify, status_script


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(project, 'WORKSPACES_ROOT', self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        base = self.root/'P'; base.mkdir()
        (base/'project.json').write_text(json.dumps(dict(project_id='P',system_title='Example',remote_root='/remote/P')))

    def fixture(self, stage='band', component=None, status='completed', rid='run-001', **extra):
        relative = query._relative(stage, rid, component)
        folder = self.root/'P'/relative
        (folder/'.run/logs').mkdir(parents=True); (folder/'output').mkdir(); (folder/'input').mkdir()
        metadata = dict(project_id='P',stage=stage,component=component,run_id=rid,status=status,
                        remote_directory='/remote/P/'+str(relative),timestamps={'completed_at':'2026-10-23T01:00:00+00:00'})
        metadata.update(extra)
        (folder/'.run/run.json').write_text(json.dumps(metadata))
        return folder

    def snapshot(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_projects_exclude_source_collection_and_keep_bad_metadata_warning(self):
        (self.root/'00_cif_input').mkdir()
        bad = self.root/'Bad'; bad.mkdir(); (bad/'project.json').write_text('broken')
        result = query.list_projects()
        self.assertEqual([x['project'] for x in result['projects']], ['Bad','P'])
        self.assertTrue(result['projects'][0]['warnings'])

    def test_components_are_not_merged_and_archived_runs_are_excluded(self):
        for component in ('combined','substrate','adsorbate'): self.fixture('chgdiff',component)
        for component in ('01_singlepoint','02_singlepoint','03_cohp'): self.fixture('cohp',component)
        archive = self.root/'P/99_archive/01_opt/run-099'; archive.mkdir(parents=True)
        self.assertEqual(len(query.list_runs('P')['runs']), 6)
        with self.assertRaises(ValueError): query.get_run('P','cohp','run-001')
        with self.assertRaises(ValueError): query.get_run('P','chgdiff','run-001')

    def test_upstream_uses_recorded_source_not_same_run_number(self):
        self.fixture(source_static_run='run-007', dependencies=['02_static/run-007'])
        upstream = query.get_run('P','06_band','run-001')['upstream']
        self.assertEqual(len(upstream), 1)
        self.assertEqual(upstream[0]['run'], 'run-007')
        self.assertEqual(upstream[0]['recorded_in'], ['dependencies','source_static_run'])

    def test_calculation_success_and_plot_failure_are_separate(self):
        folder = self.fixture(status='failed')
        path = folder/'.run/logs/workflow/state.json'; path.parent.mkdir()
        path.write_text(json.dumps(dict(status='failed',current_step='plot',error='plot failed',steps={
            'wait':dict(status='completed',finished_at='2026-10-23T01:00:00+00:00',result={
                'remote':'/remote/P/06_band/run-001','active':False,'normal_end':True,'converged':True})})))
        result = query.get_run('P','band','run-001')
        self.assertEqual(result['calculation']['status'], 'completed')
        self.assertEqual(result['workflow']['status'], 'failed')
        self.assertEqual(result['workflow']['current_step'], 'plot')

    def test_substrate_snapshot_cannot_certify_combined(self):
        folder = self.fixture('chgdiff','combined',status='submitted')
        path = folder/'.run/logs/workflow/state.json'; path.parent.mkdir()
        path.write_text(json.dumps(dict(steps={'wait_substrate':{'result':dict(remote='/remote/P/04_chgdiff/substrate/run-001',normal_end=True,converged=True)}})))
        self.assertEqual(query.get_run('P','chgdiff','run-001','combined')['calculation']['status'], 'unknown')

    def test_default_queries_are_offline_and_create_no_records_or_locks(self):
        self.fixture()
        before = self.snapshot()
        with patch('remote.query_status.observe') as observe:
            query.list_projects(); query.list_runs('P'); query.get_run('P','band','run-001'); query.list_results('P','band','run-001')
            observe.assert_not_called()
        self.assertEqual(before, self.snapshot())
        self.assertFalse(list(self.root.rglob('*.lock')))

    def test_latest_standalone_plot_failure_is_visible_without_failing_calculation(self):
        folder = self.fixture()
        record = folder/'.run/logs/plotting/operation/result.json'
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps(dict(status='failed',source_run='run-001',error='MCP unavailable')))
        result = query.get_run('P','band','run-001')
        self.assertEqual(result['calculation']['status'],'completed')
        self.assertEqual(result['postprocess']['latest_plot']['error'],'MCP unavailable')
        self.assertIn('postprocess_failed',[x['code'] for x in result['warnings']])

    def test_remote_failure_returns_unknown_without_changing_success_record(self):
        self.fixture(); before = self.snapshot()
        with patch('remote.query_status.observe',side_effect=ConnectionError('offline')):
            result = query.get_run('P','band','run-001',refresh_remote=True)
        self.assertEqual(result['calculation']['status'], 'unknown')
        self.assertEqual(result['calculation']['recorded_status'], 'completed')
        self.assertFalse(result['calculation']['verified'])
        self.assertEqual(result['refresh_status'], 'failed')
        self.assertEqual(before, self.snapshot())

    def test_live_queue_and_timestamp_are_returned_without_writes(self):
        self.fixture(job_id='123.sample01'); before = self.snapshot()
        with patch('remote.query_status.observe',return_value=dict(queue_state='Q',normal_end=False,converged=False,job_id='123.sample01',checked_at='NOW')) as observe:
            result = query.get_run('P','band','run-001',refresh_remote=True)
        observe.assert_called_once_with('/remote/P/06_band/run-001','band',None,'123.sample01')
        self.assertEqual(result['calculation']['status'], 'queued')
        self.assertEqual(result['calculation']['checked_at'], 'NOW')
        self.assertEqual(before, self.snapshot())

    def test_postprocess_stages_do_not_query_pbs(self):
        for stage in ('elf','bader'):
            self.fixture(stage)
            with patch('remote.query_status.observe') as observe:
                result = query.get_run('P',stage,'run-001',refresh_remote=True)
                self.assertEqual(result['refresh_status'], 'not_applicable')
                observe.assert_not_called()

    def test_missing_and_corrupt_manifest_do_not_crash_or_claim_verified_success(self):
        folder = self.fixture()
        for value in ('bad-json','[]'):
            (folder/'.run/run.json').write_text(value)
            result = query.get_run('P','band','run-001')
            self.assertEqual(result['calculation']['status'], 'unknown')
            self.assertTrue(result['warnings'])
        (folder/'.run/run.json').unlink()
        self.assertTrue(query.list_runs('P')['runs'][0]['warnings'])

    def test_identity_mismatch_blocks_remote_connection(self):
        folder = self.fixture()
        meta = folder/'.run/run.json'; d=json.loads(meta.read_text());d['project_id']='Other';meta.write_text(json.dumps(d))
        with patch('remote.query_status.observe') as observe:
            result = query.get_run('P','band','run-001',refresh_remote=True)
            self.assertEqual(result['refresh_status'], 'unavailable'); observe.assert_not_called()

    def test_valid_json_with_invalid_field_types_is_diagnosed_not_executed(self):
        folder = self.fixture()
        path = folder/'.run/run.json'; data = json.loads(path.read_text())
        data.update(status=['completed'],job_id={'unexpected':'value'})
        path.write_text(json.dumps(data))
        with patch('remote.query_status.observe') as observe:
            result = query.get_run('P','band','run-001',refresh_remote=True)
            self.assertEqual(result['calculation']['status'],'unknown')
            self.assertIn('invalid_record_field',[x['code'] for x in result['warnings']])
            observe.assert_not_called()

    def test_legacy_chgdiff_remote_is_explicitly_preserved(self):
        self.fixture('chgdiff','substrate',remote_directory='/remote/P/04_chgdiff/combined/run-001/substrate')
        result = query.get_run('P','chgdiff','run-001','substrate')
        self.assertEqual(result['paths']['remote'], '/remote/P/04_chgdiff/combined/run-001/substrate')

    def test_cross_run_remote_path_is_not_queried(self):
        self.fixture(remote_directory='/remote/P/06_band/run-002')
        with patch('remote.query_status.observe') as observe:
            result = query.get_run('P','band','run-001',refresh_remote=True)
            self.assertEqual(result['calculation']['status'],'unknown'); observe.assert_not_called()

    def test_path_traversal_and_ambiguous_components_are_rejected(self):
        for project_id,stage,rid,component in [('../P','band','run-001',None),('P','band','../run-001',None),('P','band','run-000',None),('P','cohp','run-001','../03_cohp'),('P','band','run-001','combined')]:
            with self.subTest(project_id=project_id,stage=stage,rid=rid,component=component):
                with self.assertRaises(ValueError): query.get_run(project_id,stage,rid,component)

    def test_symlink_run_and_export_are_not_followed_outside_run(self):
        folder = self.fixture(); outside=self.root/'external';outside.mkdir();(outside/'secret.dat').write_text('private')
        (folder/'output/vaspkit').symlink_to(outside,target_is_directory=True)
        result = query.list_results('P','band','run-001')
        self.assertFalse(result['exports'])
        self.assertFalse(any('secret' in x['relative_path'] for x in result['results']))
        bad=self.root/'P/06_band/run-002';bad.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(ValueError): query.get_run('P','band','run-002')

    def test_inventory_reports_missing_labels_empty_data_and_keeps_existing_images(self):
        folder=self.fixture();batch=folder/'output/vaspkit/211-band';batch.mkdir(parents=True)
        (batch/'REFORMATTED_BAND_UP.dat').write_text('data')
        result=query.list_results('P','band','run-001')
        self.assertFalse(result['available_actions'][0]['ready_by_files'])
        (batch/'KLABELS').write_text('labels')
        self.assertTrue(query.list_results('P','band','run-001')['available_actions'][0]['ready_by_files'])
        (batch/'REFORMATTED_BAND_UP.dat').write_text('')
        self.assertFalse(query.list_results('P','band','run-001')['available_actions'][0]['ready_by_files'])

    def test_bader_analysis_inventory_does_not_run_analysis(self):
        folder=self.fixture('bader')
        for relative in ('input/POSCAR','output/ACF.dat','output/ZVAL.txt'):(folder/relative).write_text('data')
        before=self.snapshot()
        result=query.list_results('P','bader','run-001')
        self.assertTrue(result['available_actions'][0]['ready_by_files'])
        self.assertEqual(before,self.snapshot())

    def test_cli_output_is_json_and_refresh_failure_is_nonzero(self):
        from cli.query import main
        self.fixture()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['run','P','band','run-001']),0)
        self.assertEqual(json.loads(out.getvalue())['project'],'P')
        with patch('remote.query_status.observe',side_effect=RuntimeError('offline')),contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['run','P','band','run-001','--refresh-remote']),1)
        self.assertEqual(json.loads(out.getvalue())['calculation']['status'],'unknown')


class RemoteQueryTests(unittest.TestCase):
    def execute(self, folder, stage='band', component=None, queue='', job_id=None):
        stream=io.StringIO()
        with patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=queue,stderr='')),contextlib.redirect_stdout(stream):
            exec(compile(status_script(str(folder),stage,component,job_id),'<remote-query>','exec'),{})
        return json.loads(stream.getvalue().split('__QUERY_STATUS__',1)[1])

    def test_queue_missing_is_not_success(self):
        self.assertEqual(classify({'queue_state':None,'job_id':'123'}),'incomplete')
        self.assertEqual(classify({'queue_state':None}),'unknown')
        self.assertEqual(classify({'queue_state':'R','normal_end':True,'converged':True}),'running')
        self.assertEqual(classify({'normal_end':True,'converged':False}),'unconverged')
        self.assertEqual(classify({'active':True}),'active')

    def test_real_script_matches_exact_workdir_and_does_not_modify_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'OUTCAR').write_text('General timing and accounting')
            queue=f'Job Id: 123.sample01\n    job_state = Q\n    Variable_List = PBS_O_WORKDIR={folder},A=B\n'
            snapshot=self.execute(folder,queue=queue,job_id='123.sample01')
            self.assertEqual(snapshot['queue_state'],'Q')
            self.assertEqual(sorted(p.name for p in folder.iterdir()),['OUTCAR'])
            self.assertEqual(classify(self.execute(folder)),'completed')

    def test_job_id_workdir_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue='Job Id: 123.sample01\n    job_state = R\n    Variable_List = PBS_O_WORKDIR=/other/run-001,A=B\n'
            with self.assertRaises(RuntimeError):self.execute(Path(tmp),queue=queue,job_id='123.sample01')

    def test_lobster_does_not_use_vasp_outcar_as_completion_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'OUTCAR').write_text('General timing and accounting')
            result=self.execute(folder,stage='cohp',component='03_cohp')
            self.assertFalse(result['normal_end'])
            (folder/'lobsterout').write_text('finished in 0 h 30 min')
            finished = self.execute(folder,stage='cohp',component='03_cohp')
            self.assertEqual(classify(finished),'completed')
            self.assertIsNone(finished['converged'], 'LOBSTER 正常完成不代表 VASP 收敛或投影质量通过')
