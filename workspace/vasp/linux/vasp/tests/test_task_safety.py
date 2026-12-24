"""Submission races, durable stop and model-free card monitoring, all simulated."""
import concurrent.futures
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from core import project,run,workflow,task_control
from remote import workflow_control as control,workflow_jobs as jobs,card_monitor,workflow_runner as runner


class TaskSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.enterContext(patch.object(project,'WORKSPACES_ROOT',self.base/'workspaces'))
        self.enterContext(patch.object(task_control,'STATE_ROOT',self.base/'control'))
        self.root=project.local_project_root('P');self.root.mkdir(parents=True)
        (self.root/'project.json').write_text(json.dumps(dict(project_id='P',remote_root='/remote/P')))
        self.calls=[]

    def create(self,stage='dos',options=None):
        self.calls.append(stage)
        _,folder=run.create_run(self.root,stage,f'run-{len(self.calls):03d}')
        run.write_manifest(folder,dict(project_id='P',stage=stage,run_id=folder.name,status='prepared'))
        workflow.create(folder,'P',stage,options or {})
        return folder

    def test_concurrent_and_repeated_start_allocate_once(self):
        def make():
            time.sleep(.03)
            return self.create(options={'source_run':'run-001'})
        def start(_):return task_control.start_once('P','dos',{'source_run':'run-001'},make)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            folders=list(pool.map(start,range(12)))
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(set(folders)),1)
        self.assertEqual(start(None),folders[0])

    def test_unknown_outcome_is_not_retried(self):
        def fail():
            self.calls.append('side effect');raise ConnectionError('lost response')
        with self.assertRaises(ConnectionError):task_control.start_once('P','dos',{},fail)
        with self.assertRaisesRegex(RuntimeError,'意图'):task_control.start_once('P','dos',{},fail)
        self.assertEqual(len(self.calls),1)

    def test_dos_chain_allocates_one_static_anchor(self):
        def create(project_id,stage,options):
            self.assertEqual((project_id,stage),('P','static'))
            self.assertEqual(options['source_run'],'run-007')
            self.assertEqual(options['dos_chain']['requests'],[('111',[])])
            return self.create('static',options)
        with patch.object(runner,'_start_new',side_effect=create) as start:
            first=runner.start_dos_chain('P','run-007',{'requests':[('111',[])]})
            second=runner.start_dos_chain('P','run-007',{'requests':[('111',[])]})
        self.assertEqual(first,second)
        self.assertEqual(start.call_count,1)

    def test_dos_chain_reuses_only_compatible_completed_static(self):
        _,opt=run.create_run(self.root,'opt','run-007')
        (opt/'output/CONTCAR').write_text('structure')
        static=self.create('static',{'source_run':'run-007'})
        inputs={'POSCAR':'structure','INCAR':'ISPIN=2\nLMAXMIX=4\nLCHARG=.TRUE.\n',
                'POTCAR':'potcar','KPOINTS':'kpoints','runvasp.pbs':'pbs'}
        for name,text in inputs.items():(static/'input'/name).write_text(text)
        (static/'output/CHGCAR').write_text('charge')
        hashes={name:{'sha256':run.sha256(static/'input'/name)} for name in inputs}
        run.update_manifest(static,status='completed',source_opt_run='run-007',
                            remote_planned='/remote/P/02_static/'+static.name,input_files=hashes)
        dos=self.create('dos',{'source_run':static.name,'requests':[('111',[])]})
        snapshot={'normal_end':True,'converged':True,'active':False}
        with patch.object(runner.jobs,'inspect',return_value=snapshot), \
                patch.object(runner,'start',return_value=dos) as start, \
                patch.object(runner,'_start_new',side_effect=AssertionError('must reuse Static')):
            result=runner.start_dos_chain('P','run-007',{'requests':[('111',[])]})
        self.assertEqual(result,dos)
        start.assert_called_once_with('P','dos',{'requests':[('111',[])],'source_run':static.name})
        self.assertTrue(run.read_manifest(dos)['static_reused'])
        self.assertEqual(run.read_manifest(static)['downstream_dos_run'],dos.name)

    def test_force_new_static_policy_skips_compatible_static(self):
        anchor=self.create('static')
        with patch.object(runner,'_start_new',return_value=anchor) as create, \
                patch.object(runner,'dos_compatible_static',side_effect=AssertionError('must not scan')):
            result=runner.start_dos_chain('P','run-007',{'requests':[('111',[])],
                                          'static_policy':'force_new'},repeat_token='full-rerun-1')
        self.assertEqual(result,anchor)
        create.assert_called_once_with('P','static',{'source_run':'run-007',
                                       'dos_chain':{'requests':[('111',[])]}})

    def test_static_chain_boundary_starts_pinned_dos_once(self):
        static=self.create('static',{'source_run':'run-007','dos_chain':{'requests':[('111',[])]}})
        run.update_manifest(static,remote_planned='/remote/P/02_static/'+static.name,
                            source_opt_run='run-007',dependencies=['01_opt/run-007'])
        dos=self.create('dos',{'source_run':static.name,'requests':[('111',[])]})
        with patch.object(runner,'start',return_value=dos) as start:
            name,action=runner.actions(static)[-1]
            self.assertEqual(name,'start_dos')
            result=action(workflow.read(static))
        start.assert_called_once_with('P','dos',{'requests':[['111',[]]],'source_run':static.name})
        self.assertEqual(result['run_id'],dos.name)
        self.assertEqual(run.read_manifest(static)['downstream_dos_run'],dos.name)
        self.assertEqual(run.read_manifest(dos)['chain_static_run'],static.name)

    def test_static_chain_boundary_obeys_stop_fence(self):
        static=self.create('static',{'source_run':'run-007','dos_chain':{'requests':[('111',[])]}})
        run.update_manifest(static,remote_planned='/remote/P/02_static/'+static.name,
                            source_opt_run='run-007',dependencies=['01_opt/run-007'])
        task_control.set_enabled('P',False)
        with patch.object(runner,'start') as start, self.assertRaisesRegex(RuntimeError,'项目已停止'):
            runner.actions(static)[-1][1](workflow.read(static))
        start.assert_not_called()

    def test_legacy_workflow_recovered_and_explicit_repeat_distinct(self):
        old=self.create(options={'source_run':'run-001'})
        self.assertEqual(task_control.start_once('P','dos',{'source_run':'run-001'},lambda:self.fail('no new run')),old)
        new=task_control.start_once('P','dos',{'source_run':'run-001'},lambda:self.create(),repeat_token='user-rerun-1')
        self.assertNotEqual(new,old)
        self.assertEqual(task_control.start_once('P','dos',{'source_run':'run-001'},lambda:self.fail(),repeat_token='user-rerun-1'),new)

    def test_stop_fences_start_and_resume_even_after_new_read(self):
        folder=self.create()
        task_control.set_enabled('P',False)
        with self.assertRaisesRegex(RuntimeError,'项目已停止'):
            task_control.start_once('P','dos',{},lambda:self.fail())
        with patch.object(jobs,'_submit') as submit:
            with self.assertRaisesRegex(RuntimeError,'项目已停止'):jobs.submit(folder,'/remote/P/dos/run-001')
            submit.assert_not_called()
        self.assertTrue(task_control.read('P')['stopped'])
        task_control.set_enabled('P',True)
        workflow.atomic_json(folder/'.run/stop.json',{'stopped_at':run.now()})
        with self.assertRaisesRegex(RuntimeError,'run 已停止'):task_control.require_run_enabled(folder)

    def test_project_stop_preserves_files_and_reports_partial_failure(self):
        a=self.create();b=self.create();(a/'output/saved').write_text('keep')
        def cancel(folder):
            self.assertTrue(task_control.read('P')['stopped'])
            if folder==b:raise RuntimeError('queue unavailable')
            return [{'verified_absent':True}]
        with patch.object(control,'disable_project_automations',return_value=[]),patch.object(control,'stop_and_cancel',side_effect=cancel):
            result=control.stop_project('P')
        self.assertEqual(result['status'],'failed')
        self.assertTrue(result['submission_blocked'])
        self.assertEqual((a/'output/saved').read_text(),'keep')
        self.assertEqual(len(result['results']),2)

    def test_cancel_checks_remote_identity_and_queue_absence(self):
        folder=self.create();run.update_manifest(folder,job_id='123.master',remote_directory='/remote/P/dos/run-001')
        output='Job Id: 123.master\n Variable_List = PBS_O_WORKDIR=/remote/P/dos/run-001\n'
        from types import SimpleNamespace
        def remote(script):
            import contextlib,io
            capture=io.StringIO()
            with patch('subprocess.run',side_effect=[SimpleNamespace(returncode=0,stdout=output),SimpleNamespace(returncode=0,stdout=''),SimpleNamespace(returncode=0,stdout='')]),contextlib.redirect_stdout(capture):
                exec(compile(script,'<simulated remote>','exec'),{})
            return json.loads(capture.getvalue().split('__WORKFLOW__')[1])
        with patch.object(control,'remote_call',side_effect=remote):receipt=control.cancel_job(folder)
        self.assertTrue(receipt['verified_absent'])
        self.assertEqual(run.read_manifest(folder)['status'],'cancelled')

    def test_monitor_publishes_completion_next_poll_then_exits(self):
        folder=self.create('opt');path=run.log_dir(folder)/'card-monitor/state.json'
        workflow.atomic_json(path,dict(project_id='P',run_id=folder.name,session_key='chat',agent_id='vasp',interval_seconds=60))
        snapshots=iter([dict(calculation_status='running',calculation_complete=False),dict(calculation_status='completed',calculation_complete=True)])
        updates=[];sleeps=[]
        def refresh(config):
            result=next(snapshots);updates.append(result);return result
        result=card_monitor.observe(path,refresh=refresh,sleep=sleeps.append)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(len(updates),2)
        self.assertEqual(len(sleeps),1)
        self.assertLessEqual(sleeps[0],60)
        self.assertEqual(len(self.calls),1)

    def test_monitor_retries_failure_without_starting_computation(self):
        folder=self.create('opt');path=run.log_dir(folder)/'card-monitor/state.json'
        workflow.atomic_json(path,dict(project_id='P',run_id=folder.name,session_key='chat',agent_id='vasp',interval_seconds=60))
        with patch.object(card_monitor,'tick',side_effect=[ConnectionError('offline'),dict(calculation_status='failed')]) as tick:
            result=card_monitor.observe(path,sleep=lambda _:None)
        self.assertEqual(tick.call_count,2)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(len(self.calls),1)

    def test_stop_waits_for_inflight_submit_then_blocks_later_attempts(self):
        import threading
        folder=self.create();entered=threading.Event();release=threading.Event()
        def submit(*args):
            entered.set();release.wait(3);return {'job_id':'123.master'}
        with patch.object(jobs,'_submit',side_effect=submit):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(jobs.submit,folder,'/remote/P/dos/run-001')
                self.assertTrue(entered.wait(2))
                stop=pool.submit(task_control.set_enabled,'P',False)
                time.sleep(.03);self.assertFalse(stop.done())
                release.set();first.result();stop.result()
            with self.assertRaisesRegex(RuntimeError,'项目已停止'):jobs.submit(folder,'/remote/P/dos/run-001')

    def test_cancelled_duplicate_is_never_reported_as_started(self):
        folder=task_control.start_once('P','dos',{},self.create)
        run.update_manifest(folder,status='cancelled')
        with self.assertRaisesRegex(RuntimeError,'已停止'):
            task_control.start_once('P','dos',{},lambda:self.fail('no new run'))

    def test_automation_stop_leaves_unrelated_jobs_alone(self):
        from types import SimpleNamespace
        before={'jobs':[dict(id='calc',enabled=True,name='P 收敛巡检',payload={}),
                        dict(id='other',enabled=True,name='Other-P 收敛巡检',payload={}),
                        dict(id='memory',enabled=True,name='Memory',payload={})]}
        after={'jobs':[dict(id='calc',enabled=False),dict(id='other',enabled=True),dict(id='memory',enabled=True)]}
        with patch('subprocess.run',side_effect=[SimpleNamespace(stdout=json.dumps(before)),SimpleNamespace(returncode=0),SimpleNamespace(stdout=json.dumps(after))]) as command:
            result=control.disable_project_automations('P')
        self.assertEqual(result,[dict(id='calc',status='disabled')])
        self.assertEqual(command.call_args_list[1].args[0],['openclaw','automations','disable','calc'])

    def test_refresh_failure_publishes_unknown_without_old_steps(self):
        from cli import progress_card
        folder=self.create('opt')
        info=dict(project='P',stage='opt',run=folder.name,component=None,
                  paths=dict(local=str(folder),remote='/remote/P/01_opt/run-001'),
                  calculation=dict(status='running',job_id='123',verified=True,freshness='current',checked_at='2026-10-26T00:00:00+00:00'),
                  remote_snapshot=dict(progress=dict(completed_ionic_steps=19)))
        with patch.object(progress_card.query,'get_run',side_effect=[ConnectionError('offline'),info]),patch.object(progress_card,'gateway',side_effect=[{'card':{}},{'ok':True}]) as rpc:
            result=progress_card.refresh('P',folder.name,'chat',publish=True)
        self.assertEqual(result['calculation_status'],'unknown')
        self.assertIsNone(result['progress'])
        self.assertNotIn('已完成 19',rpc.call_args.args[1]['markdown'])
        self.assertEqual(rpc.call_args.args[0],'progressCard.put')


if __name__=='__main__':unittest.main()
