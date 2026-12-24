"""Run actual MCP transport against a disposable library; never writes live data."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from fastmcp import Client
from fastmcp.client.transports import StdioTransport


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, STRUCTURE_LIBRARY_ROOT=tmp, MODELING_OUTPUT_ROOT=tmp, MP_API_KEY_FILE=str(Path(tmp)/'missing-key'), MODELING_PREVIEW_ROOT=str(Path(tmp)/'previews'))
        env.pop('MP_API_KEY', None)
        transport = StdioTransport(command=sys.executable,
            args=[str(Path(__file__).with_name('server.py'))], env=env)
        async with Client(transport) as client:
            blocked = await client.call_tool('materials_project_fetch', {'material_id': 'mp-149', 'name': 'must-not-download'})
            assert blocked.data['status'] == 'needs_selection'
            assert not list(Path(tmp).glob('*/run-*'))
            tools = await client.list_tools()
            assert len(tools) == 10
            water_args = {'molecule_name': 'H2O', 'cell_angstrom': [12,12,12], 'name': 'H2O-molecule'}
            water = await client.call_tool('structure_create_molecule', water_args)
            water_again = await client.call_tool('structure_create_molecule', water_args)
            assert water.data['structure_id'] == water_again.data['structure_id']
            assert len(list((Path(tmp)/'H2O-molecule').glob('run-*'))) == 1
            result = await client.call_tool('structure_create_atom',
                {'element': 'Pd', 'cell_angstrom': [20,20,20], 'name': 'transport-test'})
            record = result.data
            if not isinstance(record, dict):
                record = json.loads(result.content[0].text)
            assert record['summary']['atoms'] == 1
            result = await client.call_tool('structure_get', {'structure_id': record['structure_id']})
            assert not result.is_error
            result = await client.call_tool('materials_project_search', {'formula': 'Si'})
            assert '密钥配置' in str(result)
            visual = await client.call_tool('structure_preview', {'structure_id': record['structure_id']})
            assert any(item.type == 'image' for item in visual.content)
            assert visual.data['status'] == 'preview_only'
            root = Path(record['outputs']['POSCAR']).parents[1]
            assert {p.name for p in root.iterdir()} == {'input','output','.run'}
            assert (root / 'output/POSCAR').stat().st_size > 0
            print('PASS: 10 tools discovered, create/get over stdio, missing-key response, output layout')


if __name__ == '__main__':
    asyncio.run(main())
