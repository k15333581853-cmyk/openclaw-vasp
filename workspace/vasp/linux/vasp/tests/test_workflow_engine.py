"""Interrupted execution, submission reconciliation and duplicate protection."""
import contextlib
import io
import json
import multiprocessing
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import workflow,run
from remote import workflow_jobs as jobs
from remote import workflow_runner as runner


def hold_lock(folder,ready,release):
    with workflow.lock(folder):ready.set();release.wait(10)

class WorkflowTests(unittest.TestCase):
    def fixture(self,root,stage='static'):
        folder=root/'local'/'run-001';inputs=folder/'input';inputs.mkdir(parents=True)
        for name in ('POSCAR','POTCAR','KPOINTS','runvasp.pbs'):(inputs/name).write_text('fixture')
        (inputs/'INCAR').write_text('ISPIN=1\n')
        run.write_manifest(folder,dict(project_id='Ru',stage=stage,run_id='run-001',status='prepared',job_id=None))
        return folder

    def test_resume_does_not_repeat_completed_submit(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));workflow.create(folder,'Ru','static')
            events=[]
            def submit(s):events.append('submit');return {'job_id':'123.master'}
            def fail(s):events.append('failed_plot');raise RuntimeError('plot failed')
            with self.assertRaises(RuntimeError):workflow.execute(folder,[('submit',submit),('plot',fail)])
            self.assertEqual(workflow.read(folder)['status'],'failed')
            def plot(s):events.append('plot');return {'image':'output/result.png'}
            state=workflow.execute(folder,[('submit',submit),('plot',plot)])
            self.assertEqual(events,['submit','failed_plot','plot']);self.assertEqual(state['status'],'completed')
            workflow.execute(folder,[('submit',submit)])
            self.assertEqual(events,['submit','failed_plot','plot'])

    def test_completed_workflow_updates_manifest_and_reconciles_on_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp),'dos');workflow.create(folder,'Ru','dos')
            workflow.execute(folder,[('plot',lambda state:True)])
            self.assertEqual(run.read_manifest(folder)['status'],'completed')
            run.update_manifest(folder,status='submitted')
            workflow.execute(folder,[('submit',lambda state:self.fail('must not resubmit'))])
            self.assertEqual(run.read_manifest(folder)['status'],'completed')

    def test_process_lock_releases_on_exit_and_blocks_manual(self):
        with tempfile.TemporaryDirectory() as tmp:
            context=multiprocessing.get_context('spawn');ready=context.Event();release=context.Event()
            process=context.Process(target=hold_lock,args=(tmp,ready,release));process.start()
            try:
                self.assertTrue(ready.wait(5));self.assertTrue(workflow.busy(tmp))
                with self.assertRaises(RuntimeError):
                    with workflow.lock(tmp):pass
            finally:release.set();process.join(5)
            self.assertFalse(workflow.busy(tmp))
            self.assertFalse((Path(tmp)/'logs').exists())

    def test_lost_submission_response_recovers_without_second_qsub(self):
        self.exercise_submit(lost=True)

    def exercise_submit(self,lost=False,definite_failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=self.fixture(root);remote=root/'remote';calls=[];fail=[definite_failure]
            class Session:
                def __init__(self,*args):pass
                def open(self):pass
                def close(self):pass
                def upload(self,source,target):Path(target).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
            def scheduler(args,**kwargs):
                if args[0]=='qstat':return SimpleNamespace(returncode=0,stdout='',stderr='')
                calls.append(args)
                if fail[0]:fail[0]=False;return SimpleNamespace(returncode=1,stdout='',stderr='queue denied')
                return SimpleNamespace(returncode=0,stdout='123.master\n',stderr='')
            def execute(script,*args,**kwargs):
                stream=io.StringIO()
                with contextlib.redirect_stdout(stream):exec(script,{})
                line=[l for l in stream.getvalue().splitlines() if l.startswith('__WORKFLOW__')][-1]
                return json.loads(line[len('__WORKFLOW__'):])
            lose=[lost]
            def run_python(session,script,marker,**kwargs):
                result=execute(script)
                if lose[0]:lose[0]=False;raise ConnectionError('response lost')
                return result
            with patch.object(jobs,'remote_call',side_effect=execute),patch.object(jobs,'run_python',side_effect=run_python),patch('server_sync.JumpSession',Session),patch('server_sync.load_config',return_value={}),patch('subprocess.run',side_effect=scheduler):
                if lost or definite_failure:
                    with self.assertRaises((ConnectionError,RuntimeError)):jobs.submit(folder,str(remote))
                result=jobs.submit(folder,str(remote))
                self.assertEqual(result['job_id'],'123.master')
                self.assertEqual(len(calls),2 if definite_failure else 1)
                self.assertEqual(run.read_manifest(folder)['job_id'],'123.master')
                self.assertTrue((remote/'.run/workflow-submission.json').is_file())

    def test_definite_qsub_failure_can_retry(self):self.exercise_submit(definite_failure=True)

    def test_unknown_intent_never_repeats_qsub(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));remote=Path(tmp)/'remote';(remote/'.run').mkdir(parents=True)
            (remote/'.run/workflow-submission.intent').write_text('pending')
            def execute(script,*args,**kwargs):
                with patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='',stderr='')) as process:
                    with self.assertRaisesRegex(RuntimeError,'提交结果未知'):exec(script,{})
                    self.assertEqual(process.call_args.args[0],['qstat','-f'])
                raise RuntimeError('提交结果未知')
            with patch.object(jobs,'remote_call',side_effect=execute):
                with self.assertRaisesRegex(RuntimeError,'提交结果未知'):jobs.submit(folder,str(remote))

    def test_inspect_distinguishes_queue_normal_exit_and_unconverged(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote=Path(tmp);(remote/'OUTCAR').write_text('General timing and accounting')
            def execute(script,**kwargs):
                stream=io.StringIO()
                with contextlib.redirect_stdout(stream):exec(script,{})
                return json.loads(stream.getvalue().split('__WORKFLOW__')[-1])
            queue=f'Job Id: 123.master\n    Variable_List = PBS_O_WORKDIR={tmp},X=1\n    job_state = R\n'
            with patch.object(jobs,'remote_call',side_effect=execute),patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=queue,stderr='')):
                result=jobs.inspect(tmp,'static');self.assertTrue(result['active']);self.assertFalse(result['converged'])
            (remote/'OUTCAR').write_text('aborting loop because EDIFF is reached\nGeneral timing and accounting')
            with patch.object(jobs,'remote_call',side_effect=execute),patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='',stderr='')):
                result=jobs.inspect(tmp,'static');self.assertFalse(result['active']);self.assertTrue(result['converged'])

    def test_failed_calculation_never_advances(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));workflow.create(folder,'Ru','static');state=workflow.read(folder)
            with patch.object(jobs,'inspect',return_value={'active':False,'normal_end':True,'converged':False,'fatal':False}):
                with self.assertRaisesRegex(RuntimeError,'未达到收敛'):runner.wait(folder,'/remote','static',state)

    def test_stage_adapters_pin_target_and_no_plots_for_opt_static(self):
        for stage in ('opt','static','dos','band','elf','chgdiff'):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);folder=self.fixture(root,stage)
                m=run.read_manifest(folder);m.update(remote_planned='/remote/Ru/'+run.STAGE_DIRS[stage]+'/run-001')
                if stage=='dos':m['source_static_run']='run-009'
                if stage=='chgdiff':m['components']={c:{'run_id':'run-001','remote_directory':f'/remote/Ru/04_chgdiff/{c}/run-001'} for c in ('combined','substrate','adsorbate')}
                run.write_manifest(folder,m);workflow.create(folder,'Ru',stage,{'requests':[['111',[]]]})
                with patch.object(runner.project,'load',return_value={'remote_root':'/remote/Ru'}):steps=runner.actions(folder)
                names=[name for name,_ in steps]
                if stage in ('opt','static'):self.assertEqual(names,['validate_source','submit','wait','archive'])
                if stage=='chgdiff':self.assertEqual(names[1:4],['submit_combined','submit_substrate','submit_adsorbate'])
                if stage=='elf':self.assertEqual(names,['render'])
                if stage=='band':self.assertEqual(names,['validate_source','submit','wait','extract','plot'])

    def test_three_system_failure_preserves_submissions_and_stops_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'04_chgdiff/combined/run-001'
            for comp in ('combined','substrate','adsorbate'):
                component=root/'04_chgdiff'/comp/'run-001'
                run.write_manifest(component,dict(stage='chgdiff',project_id='Ru',run_id='run-001'))
            m=run.read_manifest(folder);m['components']={c:{'run_id':'run-001','remote_directory':'/remote/Ru/04_chgdiff/'+c+'/run-001'} for c in ('combined','substrate','adsorbate')};run.write_manifest(folder,m)
            workflow.create(folder,'Ru','chgdiff');failure=[True]
            def inspect(remote,stage):
                return dict(active=False,normal_end=True,converged=True,fatal=failure[0] and 'substrate' in remote)
            with patch.object(runner.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(jobs,'submit',return_value={'job_id':'123.master'}) as submit,patch.object(jobs,'inspect',side_effect=inspect),patch('postprocess.extractors.chgdiff.extract',return_value=True) as extract:
                with self.assertRaisesRegex(RuntimeError,'致命'):workflow.execute(folder,runner.actions(folder))
                self.assertEqual(submit.call_count,3);extract.assert_not_called()
                failure[0]=False
                result=workflow.execute(folder,runner.actions(folder))
                self.assertEqual(result['status'],'completed');self.assertEqual(submit.call_count,3)
                extract.assert_called_once_with('Ru','run-001')

    def test_cohp_sync_failure_retries_sync_only(self):
        from core import cohp
        from postprocess.extractors import cohp as post
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,folder=cohp.create_run(root,'cohp','run-001')
            remote='/remote/Ru/08_cohp/03_cohp/run-001'
            run.write_manifest(folder,{'remote_directory':remote})
            downloads=[]
            class Session:
                def __init__(self,*a):pass
                def open(self):pass
                def close(self):pass
                def download(self,remote,target):downloads.append(remote);target.write_text('fixture')
            summary={'bonds':[],'files':['output/COHP.png']}
            with patch.object(post.project,'local_project_root',return_value=root),patch.object(post.project,'load',return_value={'remote_root':'/remote/Ru'}),patch('server_sync.JumpSession',Session),patch('server_sync.load_config',return_value={}),patch.object(post,'run_python',return_value=True),patch.object(post,'render_results',return_value=summary) as render,patch('remote.cohp_results.sync_results',side_effect=[ConnectionError('network'),None]) as sync:
                with self.assertRaises(ConnectionError):post.extract('Ru','run-001')
                count=len(downloads)
                self.assertEqual(post.extract('Ru','run-001'),summary)
                self.assertEqual(len(downloads),count);self.assertEqual(render.call_count,1);self.assertEqual(sync.call_count,2)

    def test_cancel_refuses_job_id_from_another_directory(self):
        from remote import workflow_control as control
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));run.update_manifest(folder,remote_directory='/remote/Ru/02_static/run-001',job_id='123.master')
            def execute(script,*args,**kwargs):
                scheduler=SimpleNamespace(returncode=0,stdout='Job Id: 123.master\n    Variable_List = PBS_O_WORKDIR=/remote/other/run-001,X=1\n',stderr='')
                with patch('subprocess.run',return_value=scheduler) as process:
                    with self.assertRaisesRegex(RuntimeError,'不一致'):exec(script,{})
                    self.assertEqual(process.call_count,1)
                raise RuntimeError('不一致')
            with patch.object(control,'remote_call',side_effect=execute):
                with self.assertRaises(RuntimeError):control.cancel_job(folder)
            self.assertEqual(run.read_manifest(folder)['status'],'prepared')
