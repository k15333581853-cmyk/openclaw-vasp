"""Use the VESTA MCP server over stdio for scene and PNG exports.

The project extension server runs with the VESTA service interpreter so that
``vesta_mcp`` and the native helper are always the versions of that service.
"""
import asyncio
import json
import os
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# linux/vasp holds the project's core package; the service interpreter needs it too.
TOOLS_ROOT = Path(__file__).resolve().parents[3]
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
from core.service_env import service_python, service_root


async def export(source, target, record, library, profile, scale):
    server = Path(__file__).with_name('vesta_chgdiff_server.py')
    params = StdioServerParameters(command=str(service_python('vesta')), args=[str(server)],
                                   cwd=str(service_root('vesta')), env=os.environ.copy())
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            result = await session.call_tool('vesta_chgdiff_plot', {
                'input_path': str(source), 'output_path': str(target), 'library_path': library,
                'profile_path': profile, 'scale': int(scale)})
    payload = result.model_dump(mode='json')
    Path(record).write_text(json.dumps(payload, ensure_ascii=False, indent=2)+'\n')
    if getattr(result, 'isError', False):
        raise RuntimeError('VESTA MCP 返回错误')
    reports = [json.loads(c.text) for c in result.content if getattr(c, 'type', '') == 'text']
    if not reports or not all(r.get('ok') for r in reports):
        raise RuntimeError('VESTA 导出失败，详见 '+str(record))
    if not Path(target).is_file() or not Path(target).stat().st_size:
        raise RuntimeError('VESTA 没有生成非空文件')


if __name__ == '__main__':
    asyncio.run(export(*sys.argv[1:]))
