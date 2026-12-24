"""Model-to-OPT bridge, isolated files only; no network, POTCAR or PBS submission."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from ase import Atoms
from ase.io import write
from core import model_source, project, run
from stages.opt import copy_model_poscar

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('model_workflow_adapter',ROOT/'skills/common/task-management/scripts/vasp_workflow.py')
adapter=importlib.util.module_from_spec(spec);spec.loader.exec_module(adapter)


class ModelSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'workspaces';self.root.mkdir()
        scoped=patch.object(project,'WORKSPACES_ROOT',self.root);scoped.start();self.addCleanup(scoped.stop)
        self.sid='structure-'+'a'*32
        self.make_model('run-001',self.sid)

    def make_model(self,rid,sid):
        folder=self.root/'00_models'/'Cu-demo'/rid
        (folder/'output').mkdir(parents=True);(folder/'.run').mkdir()
        atoms=Atoms('CuC2',positions=[[0,0,1],[0,0,0],[1.4,0,0]],cell=[8,8,15],pbc=True)
        write(folder/'output/POSCAR',atoms,format='vasp')
        write(folder/'output/Cu-demo.cif',atoms)
        (folder/'output/structure.json').write_text('{}')
        record=dict(storage_kind='model',structure_id=sid,name='Cu-demo',material_name='Cu-demo',run_id=rid,
                    hashes={str(p.relative_to(folder)):run.sha256(p) for p in (folder/'output').iterdir()})
        (folder/'.run/run.json').write_text(json.dumps(record))
        return folder

    def selection(self):
        return adapter.dispatch(dict(action='resolve_model',name='CU-DEMO'))

    def test_unique_model_plan_is_read_only_and_pinned(self):
        result=self.selection();self.assertEqual(result['status'],'resolved')
        before={str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        plan=adapter.dispatch(dict(action='plan',project_id='Cu-demo',stage='opt',source_model=result['source_model']))
        self.assertEqual(plan['source']['structure_id'],self.sid)
        self.assertEqual(plan['options']['model_source']['poscar_sha256'],result['source_model']['poscar_sha256'])
        self.assertFalse(plan['run_allocated']);self.assertFalse((self.root/'Cu-demo').exists())
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_multiple_versions_need_choice(self):
        self.make_model('run-002','structure-'+'b'*32)
        self.assertEqual(self.selection()['status'],'needs_selection')
        self.assertEqual(model_source.resolve(name='Cu-demo',run_id='run-001')['status'],'resolved')

    def test_changed_model_or_pinned_hash_rejected(self):
        selected=self.selection()['source_model']
        (self.root/'00_models/Cu-demo/run-001/output/POSCAR').write_text('changed')
        with self.assertRaises(ValueError):model_source.verify(selected)

    def test_missing_model_does_not_fall_back(self):
        self.assertEqual(model_source.resolve(name='missing')['status'],'not_found')

    def test_model_cannot_target_reserved_area_or_change_vacuum(self):
        source=self.selection()['source_model']
        for request in [dict(project_id='00_models'),dict(options={'no_vacuum':True}),dict(stage='static')]:
            with self.assertRaises(ValueError):
                adapter.dispatch({**dict(action='plan',project_id='Cu-demo',stage='opt',source_model=source), **request})

    def test_poscar_copy_is_byte_exact_and_rejects_changed_source(self):
        selected=model_source.verify(self.selection()['source_model'])
        target=Path(self.temp.name)/'POSCAR'
        copy_model_poscar(selected['poscar'],selected['poscar_sha256'],target)
        self.assertEqual(target.read_bytes(),Path(selected['poscar']).read_bytes())
        with self.assertRaises(ValueError):copy_model_poscar(selected['poscar'],'0'*64,target)

    def test_runner_prepares_with_exact_model_input_and_provenance(self):
        from remote import workflow_runner as runner
        selected=model_source.verify(self.selection()['source_model'])
        def prepare_stage(argv, **kwargs):
            self.assertIn('--model-poscar', argv)
            self.assertIn('--model-poscar-sha256', argv)
            folder=self.root/'Cu-demo/01_opt/run-001'
            (folder/'input').mkdir(parents=True)
            copy_model_poscar(selected['poscar'],selected['poscar_sha256'],folder/'input/POSCAR')
            run.write_manifest(folder,dict(project_id='Cu-demo',stage='01_opt',run_id='run-001'))
        with patch.object(runner,'next_id',return_value='run-001'), patch.object(runner.subprocess,'run',side_effect=prepare_stage):
            rid=runner.prepare('Cu-demo','opt',{'cif':selected['cif'],'model_source':selected})
        self.assertEqual(rid,'run-001')
        folder=self.root/'Cu-demo/01_opt/run-001'
        self.assertEqual(run.read_manifest(folder)['source_model'],selected)
        self.assertEqual(run.sha256(folder/'input/POSCAR'),selected['poscar_sha256'])

    def test_failed_preparation_keeps_model_provenance(self):
        from remote import workflow_runner as runner
        import subprocess
        selected=model_source.verify(self.selection()['source_model'])
        folder=self.root/'Cu-demo/01_opt/run-001'
        def fail_stage(argv, **kwargs):
            run.write_manifest(folder,dict(project_id='Cu-demo',stage='01_opt',run_id='run-001',status='prepare_failed'))
            raise subprocess.CalledProcessError(1,argv)
        with patch.object(runner,'next_id',return_value='run-001'), patch.object(runner.subprocess,'run',side_effect=fail_stage):
            with self.assertRaises(subprocess.CalledProcessError):
                runner.prepare('Cu-demo','opt',{'cif':selected['cif'],'model_source':selected})
        self.assertEqual(run.read_manifest(folder)['source_model'],selected)
        self.assertEqual(run.read_manifest(folder)['status'],'prepare_failed')

    def test_human_stop_fence_checked_before_model_start(self):
        with patch.object(adapter.task_control,'require_enabled',side_effect=RuntimeError('stopped')), patch.object(adapter.runner,'start') as start:
            with self.assertRaisesRegex(RuntimeError,'stopped'):
                adapter.dispatch(dict(action='start',project_id='Cu-demo',stage='opt',source_model=self.selection()['source_model']))
            start.assert_not_called()
