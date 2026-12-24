"""Real stdio acceptance for the read-only query MCP, using a temporary workspace.
Run with linux/mcp/matplotlib/.venv/bin/python from the project root.
"""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

ROOT = Path(__file__).resolve().parents[3]


def snapshot(root):
    return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}


async def check(workspace):
    env = os.environ.copy(); env['VASP_QUERY_WORKSPACES_ROOT'] = str(workspace)
    transport = StdioTransport(command=sys.executable, args=[str(ROOT/'linux/mcp/query/server.py')], env=env)
    async with Client(transport) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert names == {'vasp_query_projects','vasp_query_runs','vasp_query_run','vasp_query_results','vasp_query_queue'}, names
        response = await client.call_tool('vasp_query_projects', {})
        assert response.data['projects'][0]['project'] == 'QTest'
        response = await client.call_tool('vasp_query_runs', {'project_id':'QTest'})
        assert len(response.data['runs']) == 1
        args = dict(project_id='QTest',stage='band',run_id='run-001')
        response = await client.call_tool('vasp_query_run', args)
        assert response.data['calculation']['recorded_status'] == 'completed'
        assert response.data['refresh_status'] == 'not_requested'
        assert response.data['view'] == 'summary'
        assert 'results' not in response.data
        detail = await client.call_tool('vasp_query_run', dict(args, detail=True, limit=1))
        assert detail.data['view'] == 'detail'
        assert len(detail.data['results']) == 1
        assert detail.data['pagination']['results']['has_more']
        assert response.data['upstream'][0]['run'] == 'run-007'
        response = await client.call_tool('vasp_query_results', args)
        assert response.data['exports'] == ['211-band']
        assert response.data['available_actions'][0]['ready_by_files']
        first = await client.call_tool('vasp_query_results', dict(args,limit=1))
        nxt = first.data['pagination']['results']['next_offset']
        second = await client.call_tool('vasp_query_results', dict(args,limit=1,offset=nxt))
        assert first.data['results'][0]['path'] != second.data['results'][0]['path']
        args['run_id'] = '../run-001'
        try: await client.call_tool('vasp_query_run', args)
        except Exception: pass
        else: raise AssertionError('run traversal was accepted')
        print('Five read-only query tools, structured responses, explicit upstream, batch inventory and invalid-path rejection: PASS')


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);base=root/'QTest';folder=base/'06_band/run-001'
        (folder/'.run').mkdir(parents=True);(folder/'output/vaspkit/211-band').mkdir(parents=True)
        (base/'project.json').write_text(json.dumps(dict(project_id='QTest',remote_root='/remote/QTest')))
        (folder/'.run/run.json').write_text(json.dumps(dict(project_id='QTest',stage='band',run_id='run-001',status='completed',dependencies=['02_static/run-007'])))
        (folder/'output/vaspkit/211-band/REFORMATTED_BAND_UP.dat').write_text('0 1\n1 2\n')
        (folder/'output/vaspkit/211-band/KLABELS').write_text('GAMMA 0\nX 1\n')
        before=snapshot(root);asyncio.run(check(root));assert before==snapshot(root)
        assert not list(root.rglob('*.lock'))
        print('ALL QUERY MCP CHECKS PASSED; workspace unchanged, no jobs, no files generated')


if __name__=='__main__':main()
