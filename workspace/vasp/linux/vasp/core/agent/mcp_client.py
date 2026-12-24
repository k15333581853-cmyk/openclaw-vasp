"""Only the two fixed project MCP services; no arbitrary command/tool registration."""
import asyncio
from contextlib import AsyncExitStack
import json
import os
from core.project import REPO_ROOT
from core.service_env import service_python

QUERY={'vasp_query_projects','vasp_query_runs','vasp_query_run','vasp_query_results','vasp_query_queue'}
READ_ONLY=QUERY|{'vasp_analysis_capabilities','vasp_check_structure','vasp_check_results'}
EXTRACTION={'vasp_extract_dos','vasp_extract_band'}
WRITES={'vasp_analyze_bader','vasp_analysis_plot_dos','vasp_analysis_plot_band',
        'vasp_analysis_plot_cohp','vasp_analysis_plot_elf','vasp_analysis_plot_chgdiff'}
ALLOWED=READ_ONLY|WRITES|EXTRACTION


class MCPTools:
    def __init__(self,config,workspaces_root=None):
        self.config=config;self.workspaces_root=workspaces_root
        self.clients={};self.catalog={};self.stack=AsyncExitStack()

    async def __aenter__(self):
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport
        try:
            for folder,env_name in [('query','VASP_QUERY_WORKSPACES_ROOT'),('analysis','VASP_ANALYSIS_WORKSPACES_ROOT')]:
                env=os.environ.copy()
                env['FASTMCP_SHOW_SERVER_BANNER']='false'
                env['FASTMCP_LOG_LEVEL']='WARNING'
                # Do not pass model credentials to unrelated scientific services.
                for name in (self.config['api_key_env'],'OPENAI_API_KEY','DEEPSEEK_API_KEY','MINIMAX_API_KEY'):env.pop(name,None)
                if self.workspaces_root:env[env_name]=str(self.workspaces_root)
                transport=StdioTransport(command=str(service_python('matplotlib')),
                    args=[str(REPO_ROOT/'linux/mcp'/folder/'server.py')],env=env)
                client=await self.stack.enter_async_context(Client(transport,timeout=self.config['tool_timeout_seconds']))
                tools=await client.list_tools()
                for tool in tools:
                    if tool.name not in ALLOWED:continue
                    self.clients[tool.name]=client
                    parameters=getattr(tool,'input_schema',None)
                    if parameters is None:parameters=tool.inputSchema  # Older MCP SDKs.
                    schema=dict(parameters);schema['additionalProperties']=False
                    self.catalog[tool.name]=dict(type='function',function=dict(name=tool.name,
                        description=tool.description or '',parameters=schema))
            missing=ALLOWED-set(self.catalog)
            if missing:raise RuntimeError('MCP 缺少工具：'+', '.join(sorted(missing)))
            return self
        except BaseException:
            await self.stack.aclose();raise

    async def __aexit__(self,*args):await self.stack.aclose()

    def definitions(self,allow_write=False,enable_extraction=False):
        names=READ_ONLY|(WRITES if allow_write else set())|(EXTRACTION if allow_write and enable_extraction else set())
        return [self.catalog[name] for name in sorted(names)]

    def validate(self,name,arguments):
        from jsonschema import Draft202012Validator
        if name not in self.catalog:raise ValueError('工具不在允许清单')
        errors=list(Draft202012Validator(self.catalog[name]['function']['parameters']).iter_errors(arguments))
        if errors:raise ValueError('工具参数不符合定义：'+errors[0].message)

    async def call(self,name,arguments):
        self.validate(name,arguments)
        # No retry: a lost reply to a write may mean the write already happened.
        response=await self.clients[name].call_tool(name,arguments)
        data=response.data
        if data is None:
            texts=[c.text for c in response.content if getattr(c,'type',None)=='text']
            data=json.loads('\n'.join(texts))
        if not isinstance(data,dict):raise ValueError('MCP 业务返回值必须为 JSON 对象')
        return data
