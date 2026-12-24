"""stdio client runs in the MCP environment, independently of project Python."""
import asyncio
import json
import os
from pathlib import Path
import sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport


async def main(request,token,record):
    server=Path(__file__).resolve().parents[4]/'mcp/matplotlib/server.py'
    transport=StdioTransport(command=sys.executable,args=[str(server)],cwd=str(server.parent),env=os.environ.copy())
    async with Client(transport) as client:
        response=await client.call_tool('vasp_render_prepared_plot',dict(request_path=request,token=token))
    if getattr(response,'is_error',False) or getattr(response,'isError',False):raise RuntimeError('MCP 返回绘图错误')
    result=json.loads(next(block.text for block in response.content if getattr(block,'type','')=='text'))
    Path(record).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    if result.get('status')!='completed':raise RuntimeError('MCP 绘图未完成')


if __name__=='__main__':asyncio.run(main(*sys.argv[1:]))
