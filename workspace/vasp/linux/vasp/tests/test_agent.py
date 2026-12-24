"""Orchestration tests use scripted model replies, never paid model requests."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from core.agent.config import load,credential,validate_model
from core.agent.journal import Journal
from core.agent.model import ChatModel
from core.agent.policy import Policy
from core.agent.runtime import Agent,compact
from core.agent.mcp_client import READ_ONLY,WRITES,EXTRACTION


def call(name,args,ident='call1'):
    return dict(role='assistant',content=None,tool_calls=[dict(id=ident,type='function',function=dict(name=name,arguments=json.dumps(args)))])


class Scripted:
    key='test-secret-only'
    def __init__(self,messages):self.messages=iter(messages);self.received=[]
    async def complete(self,messages,tools):
        self.received.append(json.loads(json.dumps(messages)))
        return next(self.messages),dict(total_tokens=1)


class Tools:
    def __init__(self,responses):self.responses=responses;self.calls=[]
    def definitions(self,allow_write=False,enable_extraction=False):
        names=READ_ONLY|(WRITES if allow_write else set())|(EXTRACTION if enable_extraction and allow_write else set())
        return [dict(function=dict(name=n)) for n in sorted(names)]
    def validate(self,name,args):pass
    async def call(self,name,args):
        self.calls.append((name,args))
        value=self.responses[name]
        if callable(value):return value(args)
        return value


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.config=load('/nonexistent-agent-test-settings')
        self.scope=dict(project_id='P',stage='band',run_id='run-001')
        self.args=dict(project_id='P',stage='band',run_id='run-001')
        self.evidence=dict(project='P',stage='band',run='run-001',paths={'local':str(self.root/'run-001')},exports=['211-band'],calculation=dict(status='completed',freshness='historical'))

    def run_agent(self,replies,responses,allow_write=False,scope=None):
        model=Scripted(replies);tools=Tools(responses)
        agent=Agent(model,tools,self.config,self.scope if scope is None else scope,allow_write,journal_root=self.root/'state')
        result=asyncio.run(agent.ask('看看 P 的 Band run-001'))
        return result,model,tools,agent

    def test_orbital_description_matches_unique_batch_but_not_duplicates(self):
        p=Policy(dict(project_id='Pd',stage='dos',run_id='run-001'))
        p.begin('帮我把DOS-115那组PD-D和C-P那组重绘一份-5~5 eV')
        query=dict(project_id='Pd',stage='dos',run_id='run-001')
        chosen='115-selected-orbitals-Pd-d-C-p'
        evidence=dict(paths={'local':str(self.root)},exports=[
            '111-total-DOS','115-selected-orbitals-Pd-C-all',
            '115-selected-orbitals-C-p-Pd-d-2',chosen])
        p.observe('vasp_query_run',evidence,query)
        args=dict(project_id='Pd',run_id='run-001',export_id=chosen)
        with self.assertRaisesRegex(ValueError,'多个候选'):
            p.check('vasp_analysis_plot_dos',args,True,False)
        evidence['exports'].remove('115-selected-orbitals-C-p-Pd-d-2')
        p.observe('vasp_query_run',evidence,query)
        p.check('vasp_analysis_plot_dos',args,True,False)
        args['export_id']='115-selected-orbitals-Pd-C-all'
        with self.assertRaisesRegex(ValueError,'多个候选'):
            p.check('vasp_analysis_plot_dos',args,True,False)

    def test_missing_query_is_correctable_without_executing_write(self):
        args=dict(project_id='P',run_id='run-001',export_id='211-band')
        artifact=self.root/'run-001/output/new.png'
        artifact.parent.mkdir(parents=True);artifact.write_bytes(b'PNG')
        replies=[call('vasp_analysis_plot_band',args),call('vasp_query_run',self.args),
                 call('vasp_analysis_plot_band',args),dict(role='assistant',content='图片已生成。')]
        result,_,tools,_=self.run_agent(replies,{
            'vasp_query_run':self.evidence,
            'vasp_analysis_plot_band':dict(status='completed',files=[str(artifact)])},True)
        self.assertEqual(result['status'],'answered')
        self.assertFalse(result['warnings'])
        self.assertFalse(result['tool_calls'][0]['executed'])
        self.assertEqual([n for n,_ in tools.calls],['vasp_query_run','vasp_analysis_plot_band'])

    def test_query_loop_and_private_trace(self):
        replies=[call('vasp_query_run',self.args),dict(role='assistant',content='已有记录显示完成；属于历史状态。')]
        result,model,tools,agent=self.run_agent(replies,{'vasp_query_run':self.evidence})
        self.assertEqual(result['status'],'answered');self.assertEqual(len(tools.calls),1)
        self.assertEqual(model.received[1][-1]['role'],'tool')
        self.assertTrue(Path(result['record']).is_file())
        self.assertEqual(Path(result['record']).stat().st_mode&0o777,0o600)

    def test_current_server_queue_does_not_require_project_or_run(self):
        replies=[call('vasp_query_queue',{}),dict(role='assistant',content='当前账号没有 PBS 活动任务。')]
        queue=dict(status='completed',verified=True,freshness='current',jobs=[],running_count=0,active_count=0)
        r,_,tools,_=self.run_agent(replies,{'vasp_query_queue':queue},scope={})
        self.assertEqual(r['status'],'answered');self.assertFalse(r['warnings'])
        self.assertEqual(tools.calls,[('vasp_query_queue',{})])
        self.assertEqual(r['sources'][0]['kind'],'pbs_queue')

    def test_queue_provenance_does_not_reuse_previous_run_source(self):
        model=Scripted([call('vasp_query_run',self.args),dict(role='assistant',content='历史状态。'),
                        call('vasp_query_queue',{}),dict(role='assistant',content='队列已查。')])
        queue=dict(status='completed',source='remote_pbs_queue',user='YOUR_ACCOUNT',verified=True,freshness='current',jobs=[])
        a=Agent(model,Tools({'vasp_query_run':self.evidence,'vasp_query_queue':queue}),self.config,self.scope,journal_root=self.root/'state')
        asyncio.run(a.ask('查询 P run-001'))
        r=asyncio.run(a.ask('再看一下服务器队列'))
        self.assertEqual(len(r['sources']),1)
        self.assertEqual(r['sources'][0]['kind'],'pbs_queue')

    def test_ambiguous_batch_stops_and_asks_instead_of_exhausting_call_limit(self):
        batch=call('vasp_query_run',dict(project_id='Other',stage='opt',run_id='run-001'))
        batch['tool_calls']+=call('vasp_query_run',self.args,'second')['tool_calls']
        r,model,tools,_=self.run_agent([batch],{})
        self.assertEqual(r['status'],'needs_clarification');self.assertIsNone(r['error'])
        self.assertEqual(len(model.received),1);self.assertFalse(tools.calls)
        self.assertIn('队列',r['answer']);self.assertNotIn('次数达到上限',r['answer'])
        self.assertEqual(r['tool_calls'][0]['result']['status'],'needs_clarification')

    def test_unexposed_shell_or_write_cannot_execute(self):
        for name in ['shell','vesta_delete_file','vasp_analysis_plot_band']:
            replies=[call(name,dict(project_id='P',run_id='run-001',export_id='211-band')),dict(role='assistant',content='当前无法执行。')]
            result,_,tools,_=self.run_agent(replies,{})
            self.assertEqual(tools.calls,[]);self.assertTrue(result['warnings'])

    def test_unknown_query_name_corrects_once_without_fake_operation_failure(self):
        replies=[call('vasp_query_query_results_placeholder',{}),
                 call('vasp_query_run',self.args),dict(role='assistant',content='根据历史记录完成查询。')]
        r,model,tools,_=self.run_agent(replies,{'vasp_query_run':self.evidence})
        self.assertEqual(r['status'],'answered');self.assertFalse(r['warnings'])
        self.assertEqual([n for n,_ in tools.calls],['vasp_query_run'])
        self.assertEqual(len(r['corrections']),1)
        rejection=json.loads(model.received[1][-1]['content'])
        self.assertFalse(rejection['executed'])
        self.assertIn('vasp_query_run',rejection['allowed_query_tools'])

    def test_unknown_query_repeated_is_bounded_and_stops(self):
        replies=[call('vasp_query_placeholder',{}),call('vasp_query_placeholder',{})]
        r,_,tools,_=self.run_agent(replies,{})
        self.assertEqual(r['status'],'failed');self.assertFalse(tools.calls)
        self.assertIn('再次请求',r['error']['message'])

    def test_mixed_read_batch_is_rejected_before_any_mcp_call(self):
        batch=call('vasp_query_run',self.args)
        batch['tool_calls']+=call('vasp_query_placeholder',{},'bad')['tool_calls']
        r,_,tools,_=self.run_agent([batch,call('vasp_query_run',self.args),dict(role='assistant',content='查询结果。')],{'vasp_query_run':self.evidence})
        self.assertEqual(r['status'],'answered');self.assertEqual(len(tools.calls),1)
        self.assertEqual(len(r['corrections'][0]['names']),2)

    def test_correction_does_not_hide_real_tool_failure(self):
        replies=[call('vasp_query_placeholder',{}),call('vasp_query_run',self.args),dict(role='assistant',content='完成。')]
        r,_,_,_=self.run_agent(replies,{'vasp_query_run':dict(status='failed',error={'message':'offline'})})
        self.assertEqual(r['status'],'needs_attention');self.assertTrue(r['warnings'])

    def test_unknown_write_name_is_not_aliased_or_automatically_repaired(self):
        replies=[call('vasp_analysis_plot_band_placeholder',dict(project_id='P',run_id='run-001')),dict(role='assistant',content='无法执行。')]
        r,_,tools,_=self.run_agent(replies,{},True)
        self.assertEqual(r['status'],'needs_attention');self.assertFalse(tools.calls)
        self.assertFalse(r['corrections'])

    def test_project_shorthand_enters_dialogue_but_json_stays_one_shot(self):
        from cli.agent import parser,project_shorthand
        with patch('core.query._project',return_value=(None,{},[])):
            args=project_shorthand(parser().parse_args(['Pd']))
            self.assertEqual(args.project_id,'Pd');self.assertIsNone(args.question)
            args=project_shorthand(parser().parse_args(['--json','Pd']))
            self.assertIsNone(args.project_id);self.assertEqual(args.question,'Pd')
        with patch('core.query._project',side_effect=FileNotFoundError()):
            args=project_shorthand(parser().parse_args(['看看结果']))
            self.assertEqual(args.question,'看看结果')

    def test_ambiguous_target_rejected_without_latest_selection(self):
        policy=Policy();policy.projects=['P'];policy.begin('看看 P 能带')
        policy.runs=[dict(project='P',stage='band',component=None,run=r) for r in ['run-001','run-002']]
        with self.assertRaisesRegex(ValueError,'目标尚不明确'):policy.check('vasp_query_run',self.args,False,False)

    def test_unique_target_and_context_followup(self):
        policy=Policy();policy.projects=['P'];policy.begin('看看 P 能带')
        policy.runs=[dict(project='P',stage='band',component=None,run='run-001')]
        policy.check('vasp_query_run',self.args,False,False)
        policy.observe('vasp_query_run',self.evidence,self.args);policy.begin('这个结果有哪些文件？')
        policy.check('vasp_query_results',self.args,False,False)

    def test_explicit_new_target_must_not_use_old_focus(self):
        policy=Policy(self.scope);policy.projects=['P','Other'];policy.focus=('P','band',None,'run-001')
        for question in ('看看 Other 的结果','看看 P 的 run-002'):
            policy.begin(question)
            with self.assertRaises(ValueError):policy.check('vasp_query_run',self.args,False,False)

    def test_write_requires_prior_query_and_known_export(self):
        p=Policy(self.scope);p.begin('P run-001 重绘');args=dict(project_id='P',run_id='run-001',export_id='211-band')
        with self.assertRaisesRegex(ValueError,'写入前'):p.check('vasp_analysis_plot_band',args,True,False)
        p.observe('vasp_query_run',self.evidence,self.args)
        args['export_id']='missing'
        with self.assertRaisesRegex(ValueError,'导出批次'):p.check('vasp_analysis_plot_band',args,True,False)

    def test_write_output_verification_and_duplicate_suppression(self):
        folder=self.root/'run-001/output';folder.mkdir(parents=True);image=folder/'band.png';image.write_bytes(b'png')
        args=dict(project_id='P',run_id='run-001',export_id='211-band')
        replies=[call('vasp_query_run',self.args),call('vasp_analysis_plot_band',args),call('vasp_analysis_plot_band',args),dict(role='assistant',content='图片已生成。')]
        response=dict(status='completed',files=[str(image)])
        result,_,tools,_=self.run_agent(replies,{'vasp_query_run':self.evidence,'vasp_analysis_plot_band':response},True)
        self.assertEqual(result['status'],'answered');self.assertEqual(result['files'],[str(image)])
        self.assertEqual(sum(n=='vasp_analysis_plot_band' for n,_ in tools.calls),1)

    def test_missing_or_outside_artifact_is_uncertain_and_never_retried(self):
        args=dict(project_id='P',run_id='run-001',export_id='211-band')
        replies=[call('vasp_query_run',self.args),call('vasp_analysis_plot_band',args),call('vasp_analysis_plot_band',args),dict(role='assistant',content='需要核查回执。')]
        response=dict(status='completed',files=[str(self.root/'wrong.png')])
        result,_,tools,_=self.run_agent(replies,{'vasp_query_run':self.evidence,'vasp_analysis_plot_band':response},True)
        self.assertEqual(result['tool_calls'][1]['result']['error']['code'],'uncertain_write')
        self.assertEqual(sum(n=='vasp_analysis_plot_band' for n,_ in tools.calls),1)
        self.assertEqual(result['files'],[])

    def test_failed_tool_cannot_be_hidden_by_model_answer(self):
        replies=[call('vasp_query_run',self.args),dict(role='assistant',content='完成。')]
        r,_,_,_=self.run_agent(replies,{'vasp_query_run':dict(status='failed',error={'message':'offline'})})
        self.assertIn('返回失败',r['answer'])
        self.assertEqual(r['status'],'needs_attention')

    def test_reasoning_preserved_in_memory_but_not_logs(self):
        reply=call('vasp_query_run',self.args);reply['reasoning_content']='PRIVATE_THOUGHT';reply['content']='<think>ANOTHER_THOUGHT</think>'
        r,model,_,_=self.run_agent([reply,dict(role='assistant',content='结果。')],{'vasp_query_run':self.evidence})
        self.assertEqual(model.received[1][-2]['reasoning_content'],'PRIVATE_THOUGHT')
        logs=''.join(p.read_text() for p in Path(r['record']).parent.iterdir())
        self.assertNotIn('PRIVATE_THOUGHT',logs);self.assertNotIn('ANOTHER_THOUGHT',logs)

    def test_steps_and_context_limits(self):
        self.config['max_steps']=1
        r,_,_,_=self.run_agent([call('vasp_query_run',self.args)],{'vasp_query_run':self.evidence})
        self.assertEqual(r['status'],'failed');self.assertIn('步数',r['error']['message'])

    def test_trace_redacts_credentials(self):
        j=Journal(self.root/'trace',secrets=['secret-value'])
        j.event('test',{'text':'prefix secret-value','api_key':'secret-value','reasoning_content':'secret-thought'})
        text=(j.folder/'events.jsonl').read_text()
        self.assertNotIn('secret-value',text);self.assertNotIn('secret-thought',text)

    def test_compaction_retains_failure_and_marks_omission(self):
        x=compact(dict(status='failed',error='offline',results=[{'x':'z'*5000} for _ in range(500)]),2000)
        self.assertEqual(x['status'],'failed');self.assertTrue(x['context_truncated'])

    def test_credentials_missing_or_insecure(self):
        c=dict(self.config,base_url='https://example.test/v1',model='test',api_key_env='AGENT_TEST_NO_KEY',api_key_file='')
        with self.assertRaisesRegex(ValueError,'API Key'):validate_model(c)
        key=self.root/'key';key.write_text('example');key.chmod(0o644);c['api_key_file']=str(key)
        with self.assertRaisesRegex(ValueError,'0600'):credential(c)
        key.chmod(0o600);self.assertEqual(validate_model(c),'example')
        c['base_url']='http://example.test/v1'
        with self.assertRaisesRegex(ValueError,'HTTPS'):validate_model(c)

    def test_model_disconnect_does_not_leave_orphaned_tool_messages(self):
        class Broken:
            key=''
            async def complete(self,messages,tools):raise RuntimeError('network down')
        a=Agent(Broken(),Tools({}),self.config,self.scope,journal_root=self.root/'state')
        r=asyncio.run(a.ask('看看 P run-001'))
        self.assertEqual(r['status'],'failed')
        self.assertEqual([m['role'] for m in a.messages],['system','user','assistant'])

    def test_contextual_followup_keeps_provenance_without_forcing_new_calls(self):
        model=Scripted([call('vasp_query_run',self.args),dict(role='assistant',content='历史状态。'),dict(role='assistant',content='沿用 run-001 的结果。')])
        a=Agent(model,Tools({'vasp_query_run':self.evidence}),self.config,self.scope,journal_root=self.root/'state')
        asyncio.run(a.ask('P run-001 状态？'))
        r=asyncio.run(a.ask('这个呢？'))
        self.assertEqual(r['sources'][0]['run'],'run-001')
        self.assertIn('沿用前文',r['warnings'][0])

    def test_next_turn_write_requires_new_query_even_with_previous_context(self):
        p=Policy(self.scope);p.begin('P run-001 重绘')
        p.observe('vasp_query_run',self.evidence,self.args)
        args=dict(project_id='P',run_id='run-001',export_id='211-band')
        p.check('vasp_analysis_plot_band',args,True,False)
        p.begin('再重画一次')
        with self.assertRaisesRegex(ValueError,'本轮先调用'):p.check('vasp_analysis_plot_band',args,True,False)

    def test_export_ambiguity_needs_user_choice_but_unique_task_is_natural(self):
        scope=dict(project_id='P',stage='dos',run_id='run-001')
        args=dict(project_id='P',run_id='run-001',export_id='115-selected-orbitals-Pd-d-C-p')
        queryargs=dict(project_id='P',stage='dos',run_id='run-001')
        evidence=dict(self.evidence,exports=['111-total-DOS',args['export_id']])
        p=Policy(scope);p.begin('重画 P run-001 的DOS')
        p.observe('vasp_query_run',evidence,queryargs)
        with self.assertRaisesRegex(ValueError,'导出批次有多个'):p.check('vasp_analysis_plot_dos',args,True,False)
        p.begin('就画115那个，Pd-d和C-p')
        p.observe('vasp_query_run',evidence,queryargs)
        p.check('vasp_analysis_plot_dos',args,True,False)

    def test_disabled_extraction_rejected(self):
        p=Policy(self.scope);p.begin('提取')
        with self.assertRaisesRegex(ValueError,'尚未启用'):p.check('vasp_extract_band',dict(project_id='P',run_id='run-001'),True,False)


if __name__=='__main__':unittest.main()
