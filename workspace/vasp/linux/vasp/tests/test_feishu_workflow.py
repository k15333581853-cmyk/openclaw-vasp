"""Temporary-state tests: no real messages, remote connection or computation."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from remote import feishu_workflow as service
from core import project, run, workflow

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('feishu_adapter',ROOT/'skills/common/task-management/scripts/vasp_workflow.py')
adapter=importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
SESSION='agent:vasp:feishu:default:direct:user:ou_test'


class FeishuTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        for context in [patch.object(service,'STATE',self.base/'state'),
                        patch.object(service,'settings',return_value={'enabled':True,'account':'default','recipient':'ou_test'}),
                        patch.object(service,'Client')]:
            context.start();self.addCleanup(context.stop)
        service.Client.return_value.send.return_value={'data':{'message_id':'om_test'}}
        self.start={'action':'start','project_id':'Pd','stage':'dos','source':{'stage':'opt','run_id':'run-001'}}

    def propose(self,dispatch=None):
        return service.propose({'session_key':SESSION,'request':self.start},dispatch or Mock(return_value={'status':'planned'}))

    def test_proposal_only_plans_and_never_allocates(self):
        dispatch=Mock(return_value={'status':'planned','run_allocated':False})
        result=self.propose(dispatch)
        self.assertTrue(result['calculations_untouched'])
        dispatch.assert_called_once_with({**self.start,'action':'plan'})
        self.assertIn('Static→DOS',service.Client.return_value.send.call_args.args[0])

    def test_current_direct_session_retains_paired_owner_restriction(self):
        current=SESSION.replace(':direct:user:',':direct:')
        self.assertTrue(service.owner_session(current)['enabled'])
        with self.assertRaises(ValueError):service.owner_session(current+'wrong')
        with self.assertRaises(ValueError):service.owner_session(current.replace(':default:',':another:'))

    def test_other_user_or_group_rejected_before_plan(self):
        for session in ['agent:vasp:main',SESSION+'wrong','agent:vasp:feishu:default:group:oc_test']:
            dispatch=Mock()
            with self.assertRaises(ValueError):service.propose({'session_key':session,'request':self.start},dispatch)
            dispatch.assert_not_called()

    def test_duplicate_confirmation_does_not_submit_again(self):
        result=self.propose();dispatch=Mock(return_value={'status':'started','target':{'project_id':'Pd','stage':'static','run_id':'run-001'}})
        request={'session_key':SESSION,'confirmation_id':result['confirmation_id']}
        with patch.object(service,'watch',return_value={'status':'monitoring'}):
            self.assertEqual(service.confirm(request,dispatch)['status'],'started')
            self.assertEqual(service.confirm(request,dispatch)['status'],'already_processed')
        dispatch.assert_called_once_with({**self.start,'session_key':SESSION})
        self.assertFalse(service.AUTHORIZED.get())

    def test_expired_plan_and_unknown_start_never_retry(self):
        result=self.propose();request={'session_key':SESSION,'confirmation_id':result['confirmation_id']}
        path=service.STATE/'confirmations'/f"{result['confirmation_id']}.json"
        record=json.loads(path.read_text());record['expires_at']=0;workflow.atomic_json(path,record)
        dispatch=Mock()
        with self.assertRaisesRegex(ValueError,'过期'):service.confirm(request,dispatch)
        dispatch.assert_not_called()
        record['expires_at']=1e20;workflow.atomic_json(path,record)
        dispatch.side_effect=RuntimeError('uncertain submit')
        with self.assertRaises(RuntimeError):service.confirm(request,dispatch)
        with self.assertRaisesRegex(ValueError,'禁止重复'):service.confirm(request,dispatch)
        self.assertEqual(dispatch.call_count,1)
        self.assertFalse(service.AUTHORIZED.get())

    def test_direct_feishu_start_blocked_before_network(self):
        with patch.object(adapter,'validate_start',side_effect=AssertionError('must not query')):
            with self.assertRaisesRegex(ValueError,'feishu_propose'):
                adapter.dispatch({**self.start,'session_key':SESSION})

    def test_progress_updates_one_message_and_notifies_once(self):
        config={'project_id':'Pd','stage':'static','run_id':'run-001'};client=Mock()
        client.send.return_value={'data':{'message_id':'om_test'}}
        result={'markdown':'running','calculation_status':'running','calculation_complete':False,'checked_at':'now'}
        self.assertFalse(service.update(config,result,client));self.assertEqual(client.send.call_count,1)
        self.assertFalse(service.update(config,result,client));self.assertEqual(client.send.call_count,1)
        result.update(markdown='done',calculation_status='completed',calculation_complete=True)
        self.assertTrue(service.update(config,result,client));self.assertEqual(client.send.call_count,3)
        service.update(config,result,client);self.assertEqual(client.send.call_count,3)

    def test_unknown_does_not_announce_completion(self):
        client=Mock();client.send.return_value={'data':{'message_id':'om_test'}}
        result={'markdown':'unknown','calculation_status':'unknown','calculation_complete':False}
        config={'project_id':'Pd','stage':'dos','run_id':'run-001'}
        self.assertFalse(service.update(config,result,client));self.assertNotIn('terminal_receipt',config)

    def test_result_path_cannot_escape_run(self):
        folder=self.base/'run-001';(folder/'output').mkdir(parents=True)
        secret=self.base/'secret.png';secret.write_bytes(b'secret')
        (folder/'output/link.png').symlink_to(secret)
        with patch('remote.card_monitor.folder_for',return_value=folder):
            for path in [secret,folder/'output/link.png']:
                with self.assertRaises(ValueError):service.send_result({'session_key':SESSION,'project_id':'Pd','stage':'dos','run_id':'run-001','path':str(path)})
        service.Client.return_value.upload.assert_not_called()

class FeishuObservationTests(unittest.TestCase):
    def test_analysis_workflow_does_not_require_pbs(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)/'run-001';folder.mkdir()
            workflow.create(folder,'P','elf',{})
            state=workflow.read(folder);state['status']='completed';workflow.atomic_json(workflow.path(folder),state)
            with patch('remote.card_monitor.folder_for',return_value=folder):
                result=service.snapshot({'project_id':'P','stage':'elf','run_id':'run-001','session_key':SESSION,'interval_seconds':120})
            self.assertTrue(result['calculation_complete'])
            self.assertIn('本地分析',result['markdown'])

    def test_static_anchor_waits_for_child_postprocess(self):
        with tempfile.TemporaryDirectory() as temp:
            anchor=Path(temp)/'static/run-001';child=Path(temp)/'dos/run-002'
            anchor.mkdir(parents=True);child.mkdir(parents=True)
            workflow.create(anchor,'P','static',{'dos_chain':{}})
            state=workflow.read(anchor);state['status']='completed';workflow.atomic_json(workflow.path(anchor),state)
            run.write_manifest(anchor,{'downstream_dos_run':'run-002'})
            workflow.create(child,'P','dos',{})
            config={'project_id':'P','stage':'static','run_id':'run-001','session_key':SESSION,'interval_seconds':120}
            result={'calculation_complete':True,'calculation_status':'completed','markdown':'已结束'}
            with patch('remote.card_monitor.folder_for',side_effect=lambda p,r,s:anchor if s=='static' else child),patch('cli.progress_card.refresh',return_value=result):
                self.assertFalse(service.snapshot(config)['calculation_complete'])
            state=workflow.read(child);state['status']='completed';workflow.atomic_json(workflow.path(child),state)
            with patch('remote.card_monitor.folder_for',side_effect=lambda p,r,s:anchor if s=='static' else child),patch('cli.progress_card.refresh',return_value={**result,'calculation_complete':True}):
                self.assertTrue(service.snapshot(config)['calculation_complete'])


class FeishuInputTests(unittest.TestCase):
    def test_attachment_import_preserves_original_and_requires_explicit_request(self):
        from core import feishu_inputs
        from ase import Atoms
        from ase.io import write
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);inbound=root/'inbound';inbound.mkdir()
            source=inbound/'structure.cif';write(source,Atoms('C',positions=[[0,0,0]],cell=[5,5,5],pbc=True))
            workspace=root/'workspaces';workspace.mkdir()
            base=workspace/'P';base.mkdir();(base/'project.json').write_text('{"project_id":"P"}')
            with patch.object(feishu_inputs,'INBOUND',(inbound,)),patch.object(project,'WORKSPACES_ROOT',workspace),patch.object(service,'owner_session'),patch.object(service,'STATE',root/'state'):
                request={'session_key':SESSION,'path':str(source)}
                result=feishu_inputs.check_attachment(request)
                self.assertEqual(result['atom_count'],1);self.assertFalse((base/'00_source').exists())
                result=feishu_inputs.check_attachment({**request,'project_id':'P','import_source':True})
                self.assertEqual(Path(result['path']).read_bytes(),source.read_bytes())
                second=feishu_inputs.check_attachment({**request,'project_id':'P','import_source':True})
                self.assertNotEqual(result['path'],second['path']);self.assertTrue(source.exists())
                with self.assertRaises(ValueError):feishu_inputs.check_attachment({**request,'path':str(base/'project.json')})


if __name__=='__main__':unittest.main()
