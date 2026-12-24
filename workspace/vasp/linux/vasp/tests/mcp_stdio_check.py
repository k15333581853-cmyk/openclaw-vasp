"""Real MCP integration check with temporary workspaces; no VASP or network jobs.

Run with linux/mcp/matplotlib/.venv/bin/python linux/vasp/tests/mcp_stdio_check.py
The service itself is started with its own environment (linux/mcp/matplotlib/.venv).
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp')]
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from core import project,run,workflow

SERVICE_PYTHON=Path(os.environ.get('MATPLOTLIB_MCP_PYTHON',str(ROOT/'linux/mcp/matplotlib/.venv/bin/python')))
from postprocess.service import plot_result
from postprocess.extractors.cohp import render_results


def fixture(root,stage):
    relative='08_cohp/03_cohp' if stage=='cohp' else run.STAGE_DIRS[stage]
    folder=root/'McpTest'/relative/'run-001'
    run.write_manifest(folder,dict(project_id='McpTest',stage=stage,run_id='run-001',status='completed',
                                   atom_pairs=[[3,1],[3,2]],energy_range=[-2,2]))
    (folder/'output').mkdir(exist_ok=True)
    if stage in ('dos','band'):
        name='111-total-DOS' if stage=='dos' else '211-band'
        batch=folder/'output/vaspkit'/name;batch.mkdir(parents=True)
        if stage=='dos':
            (batch/'TDOS.dat').write_text('#Energy TDOS-UP TDOS-DOWN\n-4 1 1\n-2 2 2\n0 0 0\n2 3 3\n4 1 1\n')
            logs=run.log_dir(folder)/'vaspkit'/name;logs.mkdir(parents=True)
            (logs/'export.json').write_text(json.dumps(dict(energy_reference='E-Ef',source_run='run-001')))
        else:
            (batch/'KLABELS').write_text('labels\nGAMMA 0\nX 1\n')
            (batch/'REFORMATTED_BAND_UP.dat').write_text('0 -1 1\n1 -2 2\n')
    else:
        (folder/'output/ICOHPLIST.lobster').write_text('1 Pd3 C1 2.0 0 0 0 -1.2\n2 Pd3 C2 2.1 0 0 0 -1.1\n')
        (folder/'output/COHPCAR.lobster').write_text('No.1:Pd3->C1(2.0)\nNo.2:Pd3->C2(2.1)\n-1 0 0 .5 0 .6 0\n0 0 0 .7 0 .8 0\n1 0 0 .6 0 .5 0\n')
        run.log_dir(folder).mkdir(parents=True,exist_ok=True)
        (run.log_dir(folder)/'lobsterout').write_text('finished\ncharge spilling: 1.0%\n')
    return folder


async def check(workspaces):
    env=os.environ.copy();env['VASP_MCP_WORKSPACES_ROOT']=str(workspaces)
    transport=StdioTransport(command=str(SERVICE_PYTHON),args=[str(ROOT/'linux/mcp/matplotlib/server.py')],env=env)
    async with Client(transport) as client:
        tools={tool.name for tool in await client.list_tools()}
        assert {'plot','plot_matrix','vasp_plot_dos','vasp_plot_band','vasp_plot_cohp','vasp_list_results'}<=tools
        for stage,tool,batch in [('dos','vasp_plot_dos','111-total-DOS'),('band','vasp_plot_band','211-band'),('cohp','vasp_plot_cohp',None)]:
            arguments=dict(project_id='McpTest',run_id='run-001')
            if batch:arguments['export_id']=batch
            response=await client.call_tool(tool,arguments)
            assert any(getattr(block,'type','')=='image' for block in response.content),(tool,response)
            print(tool,'real stdio + inline PNG: PASS')
        result=await client.call_tool('vasp_list_results',dict(project_id='McpTest',stage='dos',run_id='run-001'))
        assert result.data['exports']==['111-total-DOS']
        try:await client.call_tool('vasp_plot_dos',dict(project_id='McpTest',run_id='run-001',export_id='../escape'))
        except Exception:pass
        else:raise AssertionError('path traversal must be rejected')
        print('fixed run, batch listing, invalid path rejection: PASS')


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);project.WORKSPACES_ROOT=root
        folders=[fixture(root,stage) for stage in ('dos','band','cohp')]
        # Existing CLI/workflow entry -> real stdio MCP -> original professional renderer.
        for stage,batch in [('dos','111-total-DOS'),('band','211-band')]:
            result=plot_result('McpTest',stage,'run-001',batch)
            assert result['status']=='completed',result
            assert result['renderer']['transport']=='MCP stdio'
            print(stage,'automatic MCP route: PASS')
        result=render_results('McpTest','run-001');assert result['renderer']['transport']=='MCP stdio'
        print('cohp automatic MCP route: PASS')
        # Completed handoff can be replayed without generating new plots.
        request=next((run.log_dir(folders[0])/'plotting').glob('*/mcp-request.json'))
        data=json.loads(request.read_text())
        env=os.environ.copy();env['VASP_MCP_WORKSPACES_ROOT']=str(root)
        async def replay():
            t=StdioTransport(command=str(SERVICE_PYTHON),args=[str(ROOT/'linux/mcp/matplotlib/server.py')],env=env)
            async with Client(t) as c:
                r=await c.call_tool('vasp_render_prepared_plot',dict(request_path=str(request),token=data['token']))
                assert r.data['reused']
                try:await c.call_tool('vasp_render_prepared_plot',dict(request_path=str(request),token='wrong'))
                except Exception:pass
                else:raise AssertionError('incorrect token accepted')
        asyncio.run(replay());print('handoff replay and bad-token rejection: PASS')
        asyncio.run(check(root))
        assert not list(root.rglob('README.md'))
        assert not [p for p in root.rglob('*.png') if '.run' in p.parts]
        print('ALL MCP INTEGRATION CHECKS PASSED; temporary results removed')


if __name__=='__main__':main()
