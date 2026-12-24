"""Real stdio Agent checks on Pd copies. --live additionally spends model tokens.
No network extraction, job submission, or writes to the real workspace.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp'),str(Path(__file__).parent)]
from core.agent.config import load
from core.agent.model import ChatModel
from core.agent.mcp_client import MCPTools
from core.agent.runtime import Agent
from mcp_analysis_check import fixture,ORIGINALS
from test_agent import Scripted,call
import hashlib


async def check(root,live):
    config=load();scope=dict(project_id='Pd',stage='band',run_id='run-001')
    async with MCPTools(config,root) as tools:
        model=Scripted([call('vasp_query_run',scope),dict(role='assistant',content='Band 状态来自历史记录。')])
        agent=Agent(model,tools,config,scope,journal_root=root.parent/'state')
        r=await agent.ask('看看 Pd Band run-001')
        assert r['status']=='answered' and r['tool_calls'][0]['result']['run']=='run-001',r
        for stage,batch,component in [('dos','115-selected-orbitals-Pd-d-C-p',None),('band','211-band',None),('cohp',None,'03_cohp'),('elf',None,None),('chgdiff',None,'combined')]:
            scope=dict(project_id='Pd',stage=stage,run_id='run-001')
            if component:scope['component']=component
            plot=dict(project_id='Pd',run_id='run-001')
            if batch:plot['export_id']=batch
            model=Scripted([call('vasp_query_run',scope),call('vasp_analysis_plot_'+stage,plot),dict(role='assistant',content='已核对派生结果。')])
            agent=Agent(model,tools,config,scope,True,journal_root=root.parent/'state')
            r=await agent.ask('重绘 Pd run-001 '+(batch or stage))
            assert r['status']=='answered' and not r['warnings'],r
            assert any(p.endswith('.png') for p in r['files']),r
            print(stage,'Agent loop → real MCP → verified PNG: PASS',flush=True)
        scope=dict(project_id='Pd',stage='bader',run_id='run-001')
        args=dict(project_id='Pd',run_id='run-001',groups=[dict(name='nearest_C',elements=['C'],center_elements=['Pd'],nearest_count=2)])
        model=Scripted([call('vasp_query_run',scope),call('vasp_analyze_bader',args),dict(role='assistant',content='保留全元素统计，并追加最近两个 C。')])
        r=await Agent(model,tools,config,scope,True,journal_root=root.parent/'state').ask('分析 Pd run-001 最近两个 C 电荷')
        assert r['status']=='answered' and not r['warnings'],r
        assert len(r['tool_calls'][-1]['result']['data']['groups'])==3
        print('Bader full-element baseline + nearest 2 C via Agent: PASS',flush=True)
        if live:
            model=ChatModel(config)
            agent=Agent(model,tools,config,dict(project_id='Pd',stage='band',run_id='run-001'),journal_root=root.parent/'live-state')
            r=await agent.ask('看看能带算完没，只用本地记录。')
            assert r['status']=='answered' and any(x['name']=='vasp_query_run' and x['result'].get('run')=='run-001' for x in r['tool_calls']),r
            follow=await agent.ask('那这个有哪些导出数据？')
            assert follow['status']=='answered' and '211-band' in follow['answer'] and any(x['run']=='run-001' for x in follow['sources']),follow
            print('Live MiniMax → query → natural follow-up context: PASS',flush=True)
            agent=Agent(model,tools,config,dict(project_id='Pd',stage='bader',run_id='run-001'),True,journal_root=root.parent/'live-state')
            r=await agent.ask('帮我看看 Pd 最近两个碳的 Bader 电荷，基础统计也要保留。')
            assert r['status']=='answered' and any(x['name']=='vasp_analyze_bader' and x['result'].get('status')=='completed' for x in r['tool_calls']),r
            print('Live MiniMax → structure selection → Bader analysis: PASS',flush=True)
            agent=Agent(model,tools,config,dict(project_id='Pd'),True,journal_root=root.parent/'live-state')
            r=await agent.ask('帮我把DOS-115那组PD-D和C-P那组重绘一份-5~5 eV，保留原图')
            assert r['status']=='answered' and any(x['name']=='vasp_analysis_plot_dos' and x['result'].get('status')=='completed' for x in r['tool_calls']),r
            assert not any(x['name'].startswith('vasp_extract') for x in r['tool_calls'])
            plots=[x for x in r['tool_calls'] if x['name']=='vasp_analysis_plot_dos' and x['executed']]
            assert plots[-1]['arguments']['export_id']=='115-selected-orbitals-Pd-d-C-p'
            assert plots[-1]['arguments']['energy_range']==[-5,5]
            print('Live MiniMax → natural orbital description → -5~5 eV replot: PASS',flush=True)
        for p in root.rglob('*'):
            if p.is_file() and p.parent.name=='run-001':raise AssertionError('Unexpected run-root file: '+str(p))
        print('Run output/.run directory boundaries: PASS',flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--live',action='store_true');args=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)/'workspaces';root.mkdir();fixture(root);asyncio.run(check(root,args.live))
    for p,digest in ORIGINALS.items():assert hashlib.sha256(p.read_bytes()).hexdigest()==digest,p
    print('ALL AGENT MCP CHECKS PASSED; original Pd sources unchanged',flush=True)


if __name__=='__main__':main()
