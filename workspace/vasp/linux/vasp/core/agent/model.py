"""Small OpenAI-compatible HTTP adapter, including MiniMax reasoning continuity."""
import asyncio
import json
import urllib.error
import urllib.request
from core.agent.config import validate_model


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('模型接口返回重定向，未向其他地址转发凭据')


class ChatModel:
    def __init__(self,config):
        self.config=config
        self.key=validate_model(config)

    async def complete(self,messages,tools):
        return await asyncio.to_thread(self._request,messages,tools)

    def _request(self,messages,tools):
        config=self.config
        body=dict(model=config['model'],messages=messages,max_completion_tokens=config['max_completion_tokens'])
        if tools:body.update(tools=tools,tool_choice='auto')
        if config['reasoning_effort']:body['reasoning_effort']=config['reasoning_effort']
        request=urllib.request.Request(config['base_url'].rstrip('/')+'/chat/completions',
            data=json.dumps(body,ensure_ascii=False).encode(),headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
        try:
            with urllib.request.build_opener(NoRedirect).open(request,timeout=config['model_timeout_seconds']) as stream:
                raw=stream.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:raise ValueError('模型响应超过 8 MiB')
            result=json.loads(raw)
        except urllib.error.HTTPError as exc:
            # Provider response bodies can echo request details: do not log them.
            raise RuntimeError(f'模型接口 HTTP {exc.code}；请检查账户权限、额度、模型名与接口地址') from None
        except (urllib.error.URLError,TimeoutError) as exc:
            raise RuntimeError('模型网络连接失败或超时；没有自动重试') from None
        choices=result.get('choices',[])
        if not choices:raise ValueError('模型没有返回 choices')
        choice=choices[0]
        if choice.get('finish_reason') in ('length','content_filter'):
            raise RuntimeError('模型输出被截断或拦截，未执行本轮工具；可调整输出上限后重试')
        message=choice.get('message',{})
        if message.get('role')!='assistant':raise ValueError('模型响应角色不正确')
        clean={k:v for k,v in message.items() if k in ('role','content','tool_calls','reasoning_content')}
        if clean.get('content') is not None and not isinstance(clean['content'],str):raise ValueError('仅支持文本模型输出')
        if not clean.get('tool_calls') and not clean.get('content'):raise ValueError('模型未返回文本或工具调用')
        # MiniMax requires full assistant content and reasoning_content on the next
        # request. Keep it in memory, never print or persist hidden reasoning.
        return clean,result.get('usage',{})
