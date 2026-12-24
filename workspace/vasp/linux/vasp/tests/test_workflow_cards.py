"""Model-free multi-stage card updates; no live server or Gateway."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from cli import progress_card as card
from core import project,run,workflow

class WorkflowCards(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name)
  self.enterContext(patch.object(project,'WORKSPACES_ROOT',self.root))
 def make(self,stage,component=None,status='running'):
  f=self.root/'P'/run.STAGE_DIRS[stage]
  if component:f/=component
  f/='run-001';(f/'.run/logs').mkdir(parents=True)
  run.write_manifest(f,dict(project_id='P',stage=stage,run_id='run-001',component=component))
  workflow.create(f,'P',stage,{})
  s=workflow.read(f);s['status']=status;workflow.atomic_json(workflow.path(f),s)
  return f
 def info(self,status='completed',fresh=True):
  return dict(calculation=dict(status=status,verified=fresh,freshness='current' if fresh else 'unavailable',job_id='123',checked_at=None),refresh_status='completed' if fresh else 'failed',warnings=[],remote_snapshot={})
 def test_calculation_end_waits_for_postprocess(self):
  self.make('dos')
  with patch.object(card.query,'get_run',return_value=self.info()):
   result=card.refresh('P','run-001',stage='dos')
  self.assertFalse(result['calculation_complete'])
  self.assertIn('等待后处理',result['markdown'])
 def test_all_non_opt_stages_complete(self):
  for stage,comp in [('static',None),('dos',None),('band',None),('bader',None),('elf',None),('chgdiff','combined')]:
   self.make(stage,comp,'completed')
   with patch.object(card.query,'get_run',return_value=self.info()):
    result=card.refresh('P','run-001',stage=stage,component=comp)
   self.assertTrue(result['calculation_complete'])
 def test_cohp_follows_recorded_third_step(self):
  f=self.make('cohp','01_singlepoint','completed')
  workflow.atomic_json(run.log_dir(f)/'pipeline/progress.json',dict(stage='completed',cohp_run='run-009'))
  with patch.object(card.query,'get_run',return_value=self.info()) as get:
   result=card.refresh('P','run-001',stage='cohp',component='01_singlepoint')
  get.assert_called_once_with('P','cohp','run-009','03_cohp',True)
  self.assertTrue(result['calculation_complete'])
 def test_failed_query_never_claims_completion(self):
  self.make('band',status='completed')
  with patch.object(card.query,'get_run',return_value=self.info(fresh=False)):
   result=card.refresh('P','run-001',stage='band')
  self.assertFalse(result['calculation_complete']);self.assertEqual(result['calculation_status'],'unknown')
 def test_preserves_layout_and_blocks_different_binding(self):
  self.make('dos',status='completed')
  old=dict(markdown='**P DOS run-001**\n- [x] 提交\n保留备注',plan=[dict(step='原步骤',status='pending')])
  with patch.object(card.query,'get_run',return_value=self.info()),patch.object(card,'gateway',side_effect=[{'card':old},{}]):
   result=card.refresh('P','run-001','session',publish=True,stage='dos')
  self.assertIn('保留备注',result['markdown']);self.assertEqual(result['plan'][0]['step'],'原步骤')
  old['markdown']+='\n<!-- vasp-card:P:band::run-001 -->'
  with patch.object(card.query,'get_run',return_value=self.info()),patch.object(card,'gateway',return_value={'card':old}),self.assertRaisesRegex(ValueError,'切换'):
   card.refresh('P','run-001','session',publish=True,stage='dos')
