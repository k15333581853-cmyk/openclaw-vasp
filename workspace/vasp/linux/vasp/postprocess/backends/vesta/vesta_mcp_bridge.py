"""stdio client for the VESTA native 2D slice MCP tool.

The service owns its interpreter: the MCP server is always started with the
VESTA service environment, never with the caller's interpreter.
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


async def main():
    source,target,distance,fraction,scale=sys.argv[1:]
    # The ELF layout rules stay in the project; the service receives the file.
    env=os.environ.copy()
    layout=Path(__file__).resolve().parents[3]/'config/elf_plot.json'
    if layout.is_file():env['VESTA_ELF_LAYOUT']=str(layout)
    params=StdioServerParameters(command=str(service_python('vesta')),args=['-m','vesta_mcp'],
                                 cwd=str(service_root('vesta')),env=env)
    failed=False
    async with stdio_client(params) as (reader,writer):
        async with ClientSession(reader,writer) as session:
            await session.initialize()
            response=await session.call_tool('vesta_elf_slice',{'input_path':source,'output_path':target,
                'distance_angstrom':float(distance),'fractional_c':float(fraction),'scale':float(scale)})
            print(json.dumps(response.model_dump(mode='json'),ensure_ascii=False))
            failed=getattr(response,'is_error',getattr(response,'isError',False))
            for content in response.content:
                if getattr(content,'type','')=='text':
                    try:failed=failed or json.loads(content.text).get('ok') is False
                    except (ValueError,AttributeError):pass
    return 1 if failed else 0


if __name__=='__main__':sys.exit(asyncio.run(main()))
