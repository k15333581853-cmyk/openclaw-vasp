"""Isolated Skill adapter checks. No real server, model, or production writes."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ase import Atoms
from ase.io import write
from core import project, run, workflow

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'skills/common/task-management/scripts/vasp_workflow.py'
spec = importlib.util.spec_from_file_location('skill_workflow_adapter', SCRIPT)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class SkillWorkflowAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / 'workspaces'
        self.workspace.mkdir()
        self.context = patch.object(project, 'WORKSPACES_ROOT', self.workspace)
        self.context.start()
        self.addCleanup(self.context.stop)
        self.atoms = Atoms('C2Pd', positions=[[0, 0, 0], [1.4, 0, 0], [0, 0, 2]], cell=[8, 8, 15], pbc=True)
        self.cif = self.base / 'source.cif'
        write(self.cif, self.atoms)
        project.ensure_project('Pd', source_cif=self.cif)
        self.folders = {}
        for stage, component in [('opt', None), ('static', None), ('chgdiff', 'combined'), ('dos', None), ('cohp', '01_singlepoint')]:
            folder = self.workspace / 'Pd' / run.STAGE_DIRS[stage]
            if component:
                folder /= component
            folder /= 'run-001'
            for child in run.RUN_SUBDIRS:
                (folder / child).mkdir(parents=True, exist_ok=True)
            write(folder / 'input/POSCAR', self.atoms, format='vasp')
            write(folder / 'output/CONTCAR', self.atoms, format='vasp')
            metadata = dict(project_id='Pd', stage=stage, run_id='run-001', status='completed',
                            input_files={'POSCAR': {'sha256': run.sha256(folder / 'input/POSCAR')}})
            if component:
                metadata['component'] = component
            run.write_manifest(folder, metadata)
            self.folders[stage] = folder

    def request(self, stage='static', **values):
        source_stage, component = adapter.SOURCES[stage]
        source = dict(stage=source_stage, run_id='run-001')
        if component:
            source['component'] = component
        return dict(action='plan', project_id='Pd', stage=stage, source=source, **values)

    def snapshot(self):
        return {str(p.relative_to(self.base)): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}

    def test_local_plan_never_connects_or_writes(self):
        before = self.snapshot()
        with patch.object(adapter.runner.jobs, 'remote_call', side_effect=AssertionError('no network')):
            result = adapter.dispatch(self.request())
        self.assertEqual(result['status'], 'planned')
        self.assertFalse(result['run_allocated'])
        self.assertFalse(result['remote_verified'])
        self.assertEqual(self.snapshot(), before)

    def test_cif_plan_is_read_only_and_does_not_create_project(self):
        before = self.snapshot()
        result = adapter.dispatch(dict(action='plan', stage='opt', project_id='New', cif=str(self.cif)))
        self.assertEqual(result['status'], 'planned')
        self.assertFalse((self.workspace / 'New').exists())
        self.assertEqual(before, self.snapshot())

    def test_existing_project_cif_mismatch_rejected_without_write(self):
        other = self.base / 'other.cif'
        write(other, Atoms('Au', positions=[[0, 0, 0]], cell=[8, 8, 8], pbc=True))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, '元素组成'):
            adapter.dispatch(dict(action='plan', stage='opt', project_id='Pd', cif=str(other)))
        self.assertEqual(before, self.snapshot())

    def test_all_explicit_source_stage_plans(self):
        for stage in adapter.SOURCES:
            options = {'requests': [{'task': '111'}]} if stage == 'dos' else {'pairs': '1-3', 'emin': -5, 'emax': 5} if stage == 'cohp' else {}
            with self.subTest(stage=stage):
                result = adapter.dispatch(self.request(stage, options=options))
                self.assertEqual(result['status'], 'planned')
                key = 'opt_run' if stage in ('cohp','dos') else 'source_run'
                self.assertEqual(result['options'][key], 'run-001')

    def test_dos_start_routes_to_protected_static_chain(self):
        request=self.request('dos',options={'requests':[{'task':'111'}]})
        request['action']='start'
        static=self.folders['static']
        workflow.create(static,'Pd','static',{'source_run':'run-001','dos_chain':{'requests':[('111',[])]}})
        with patch('remote.query_status.observe',return_value={
                'checked_at':'2026-10-25T12:00:00Z','normal_end':True,'converged':True}), \
                patch('server_sync.load_config',return_value={}), \
                patch.object(adapter.runner,'start_dos_chain',return_value=static) as start:
            result=adapter.dispatch(request)
        start.assert_called_once_with('Pd','run-001',{'requests':[('111',[])],
                                                     'static_policy':'reuse_or_create'})
        self.assertEqual(result['target']['stage'],'static')
        self.assertEqual(result['chain']['kind'],'static-to-dos')

    def test_model_adapter_cannot_enable_stopped_project(self):
        with self.assertRaisesRegex(ValueError, '未知 action'):
            adapter.dispatch({'action': 'enable', 'project_id': 'Pd'})

    def test_capabilities_do_not_advertise_enable(self):
        self.assertNotIn('enable', adapter.dispatch({'action': 'capabilities'})['actions'])

    def test_missing_or_wrong_sources_do_not_allocate(self):
        before = self.snapshot()
        for source in [None, {'stage': 'opt', 'run_id': '001'}, {'stage': 'static', 'run_id': 'run-001'},
                       {'stage': 'opt', 'run_id': 'run-001', 'project_id': 'Other'}]:
            request = self.request()
            request['source'] = source
            with self.subTest(source=source), self.assertRaises(ValueError):
                adapter.dispatch(request)
        self.assertEqual(before, self.snapshot())

    def test_dos_selection_and_orbital_conversion(self):
        result = adapter.dispatch(self.request('dos', options={'requests': [
            {'task': '115', 'selections': [{'atoms': 'pd', 'orbitals': 'D'}, {'atoms': 'c', 'orbitals': 'P'}]}],
            'energy_range': [-2, 2]}))
        self.assertEqual(result['options']['requests'], [('115', [('Pd', 'd'), ('C', 'p')])])
        self.assertEqual(result['options']['plot_options'], {'energy_range': [-2, 2]})
        self.assertEqual(result['options']['static_policy'], 'reuse_or_create')

    def test_dos_static_policy_is_bounded(self):
        request=self.request('dos',options={'requests':[{'task':'111'}],
                                            'static_policy':'force_new'})
        self.assertEqual(adapter.dispatch(request)['options']['static_policy'],'force_new')
        request['options']['static_policy']='latest'
        with self.assertRaisesRegex(ValueError,'static_policy'):
            adapter.dispatch(request)

    def test_bad_selections_rejected_before_run_creation(self):
        before = self.snapshot()
        invalid = [self.request('dos', options={'requests': [{'task': '115', 'selections': [{'atoms': 'Au', 'orbitals': 'd'}]}]}),
                   self.request('dos', options={'requests': [{'task': '111'}], 'energy_range': [3, -3]}),
                   self.request('cohp', options={'pairs': '1-99'}),
                   self.request('bader', options={'groups': [{'name': 'bad', 'atoms': '99'}]})]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                adapter.dispatch(request)
        self.assertEqual(before, self.snapshot())

    def test_start_refuses_unknown_remote_source(self):
        request = self.request()
        request['action'] = 'start'
        before = self.snapshot()
        with patch('remote.query_status.observe', side_effect=ConnectionError('offline')), \
                patch.object(adapter.runner, 'start') as start, self.assertRaisesRegex(ValueError, '实时核实'):
            adapter.dispatch(request)
        start.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def test_start_passes_explicit_source_to_existing_runner(self):
        request = self.request()
        request['action'] = 'start'
        folder = self.folders['static']
        workflow.create(folder, 'Pd', 'static', {'source_run': 'run-001'})
        with patch('remote.query_status.observe', return_value={
                'checked_at': '2026-10-25T12:00:00Z', 'normal_end': True, 'converged': True}), \
                patch('server_sync.load_config', return_value={}), \
                patch.object(adapter.runner, 'start', return_value=folder) as start:
            result = adapter.dispatch(request)
        start.assert_called_once_with('Pd', 'static', {'source_run': 'run-001'})
        self.assertEqual(result['status'], 'started')

    def test_pinned_bader_never_uses_latest_source_prepare(self):
        with patch.object(adapter.runner, 'next_id', return_value='run-002'), \
                patch.object(adapter.runner, 'launch') as launch, \
                patch.object(adapter.runner, 'prepare', side_effect=AssertionError('no latest source')):
            folder = adapter.start_pinned_bader('Pd', {'source_run': 'run-001', 'groups': None})
        state = workflow.read(folder)
        self.assertEqual(state['options']['source_run'], 'run-001')
        self.assertEqual(run.read_manifest(folder)['source_chgdiff_run'], 'run-001')
        self.assertTrue((folder / 'input').is_dir())
        launch.assert_called_once_with(folder)
        with patch.object(adapter.runner, 'next_id', return_value='run-002'), self.assertRaises(FileExistsError):
            adapter.start_pinned_bader('Pd', {'source_run': 'run-001'})

    def test_resume_requires_workflow_and_does_not_start_new_run(self):
        request = dict(action='resume', project_id='Pd', stage='static', run_id='run-001')
        with patch.object(adapter.runner, 'start') as start, self.assertRaisesRegex(ValueError, '没有 workflow'):
            adapter.dispatch(request)
        start.assert_not_called()

    def test_cancel_completed_is_noop(self):
        folder = self.folders['static']
        workflow.create(folder, 'Pd', 'static', {'source_run': 'run-001'})
        state = workflow.read(folder)
        state['status'] = 'completed'
        workflow.save(folder, state)
        before = self.snapshot()
        with patch('remote.workflow_control.stop_and_cancel') as cancel:
            result = adapter.dispatch(dict(action='cancel', project_id='Pd', stage='static', run_id='run-001'))
        cancel.assert_not_called()
        self.assertEqual(result['status'], 'already_completed')
        self.assertEqual(before, self.snapshot())

    def test_cohp_cancel_must_target_workflow_anchor(self):
        request = dict(action='cancel', project_id='Pd', stage='cohp', component='02_singlepoint', run_id='run-001')
        info = dict(stage='cohp', component='02_singlepoint')
        with patch.object(adapter, 'identity', return_value=info), \
                self.assertRaisesRegex(ValueError, '01_singlepoint'):
            adapter.dispatch(request)

    def test_analysis_reuses_bounded_operations(self):
        request = dict(action='analysis', operation='plot_band', project_id='Pd', stage='band',
                       run_id='run-001', options={'export_id': '211-band', 'plot_options': {'energy_range': [-3, 3]}})
        with patch('postprocess.operations.execute', return_value={'status': 'completed'}) as execute:
            self.assertEqual(adapter.dispatch(request)['status'], 'completed')
        execute.assert_called_once_with('plot_band', 'Pd', 'band', 'run-001', None,
                                        export_id='211-band', plot_options={'energy_range': [-3, 3]})

    def test_reject_unknown_actions_paths_and_options(self):
        for request in [dict(action='shell', command='anything'), dict(action='capabilities', command='anything'),
                        self.request(options={'encut': 999}), dict(action='plan', project_id='../Other', stage='opt', cif=str(self.cif))]:
            with self.subTest(request=request), self.assertRaises(ValueError):
                adapter.dispatch(request)

    def test_symlink_source_rejected(self):
        (self.folders['opt'] / 'output/redirect').symlink_to(self.cif)
        with self.assertRaisesRegex(ValueError, '软链接'):
            adapter.dispatch(self.request())

    def test_cli_emits_one_json_without_console_noise(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], input='{"action":"capabilities"}',
                                text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)['status'], 'completed')
        self.assertEqual(result.stderr, '')
        result = subprocess.run([sys.executable, str(SCRIPT)], input='{"action":"capabilities","extra":1}',
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
