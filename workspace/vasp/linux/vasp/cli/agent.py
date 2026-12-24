#!/usr/bin/env python3
"""Natural-language diagnosis Agent, isolated from calculation command menus."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT.parent)]
from core.agent.config import load,validate_model


def parser():
    p=argparse.ArgumentParser(description='自然语言诊断/结果分析 Agent；默认只读，不提交计算')
    p.add_argument('question',nargs='?',help='单次自然语言问题；仅给已有项目名（如 Pd）则进入该项目连续对话')
    p.add_argument('--config',help='用户私有 JSON 配置文件')
    p.add_argument('--project',dest='project_id');p.add_argument('--stage');p.add_argument('--run',dest='run_id')
    p.add_argument('--component');p.add_argument('--export',dest='export_id')
    p.add_argument('--allow-write',action='store_true',help='本会话允许按用户需求新增派生分析/图片，仍不能提交/取消/删除')
    p.add_argument('--enable-extraction',action='store_true',help='启用已验收的新增远端提取；须同时 --allow-write')
    p.add_argument('--doctor',action='store_true',help='只检查模型配置和 MCP 工具发现，不调用在线模型或写计算数据')
    p.add_argument('--json',action='store_true',help='单次请求输出 JSON 回执')
    return p


def project_shorthand(args):
    """Match existing s_vasp_* project-first usage without guessing project names."""
    if args.question and not args.project_id and not args.json and not args.doctor:
        from core import query
        try:query._project(args.question)
        except (ValueError,OSError):return args
        args.project_id=args.question;args.question=None
    return args


async def execute(args):
    from core.agent.mcp_client import MCPTools
    config=load(args.config)
    if args.enable_extraction and (not args.allow_write or not config['extraction_validated']):
        raise ValueError('新增提取须先验收并配置 extraction_validated=true，同时 --allow-write')
    if args.doctor:
        try:validate_model(config);model=dict(configured=True,model=config['model'],base_url=config['base_url'])
        except ValueError as exc:model=dict(configured=False,error=str(exc))
        async with MCPTools(config) as tools:
            result=dict(model=model,mcp=dict(connected=True,tools=sorted(tools.catalog)),api_request_sent=False)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if model['configured'] else 2
    from core.agent.model import ChatModel
    from core.agent.runtime import Agent
    from core.agent.terminal import read_question,init_line_editor
    model=ChatModel(config)
    scope={k:getattr(args,k) for k in ('project_id','stage','run_id','component','export_id') if getattr(args,k)}
    async with MCPTools(config) as tools:
        agent=Agent(model,tools,config,scope,args.allow_write,args.enable_extraction)
        if args.question:
            result=await agent.ask(args.question)
            print(json.dumps(result,ensure_ascii=False,indent=2) if args.json else result['answer'])
            return 0 if result['status'] in ('answered','needs_clarification') else 1
        if args.json:raise ValueError('--json 仅支持单次问题')
        if sys.stdin.isatty() and sys.stdout.isatty():init_line_editor()
        print('诊断与结果分析 Agent。/exit 退出，/new 清空对话上下文；任务记录保留。')
        if scope:print('当前目标：'+' / '.join(scope[k] for k in ('project_id','stage','component','run_id','export_id') if k in scope))
        print('本会话：'+('允许派生分析/重绘' if args.allow_write else '只读查询/诊断'))
        while True:
            try:question=await asyncio.to_thread(read_question)
            except EOFError:break
            except UnicodeError:
                print('这一行不是有效的 UTF-8 输入，未发送给模型、未执行任何操作。请重新输入；若反复出现，请将终端编码设置为 UTF-8。')
                continue
            if question.strip() in ('/exit','/quit'):break
            if question.strip()=='/new':
                agent=Agent(model,tools,config,scope,args.allow_write,args.enable_extraction)
                print('已清空对话上下文。');continue
            if not question.strip():continue
            result=await agent.ask(question);print('Agent：'+result['answer'])
    return 0


def main(argv=None):
    args=project_shorthand(parser().parse_args(argv))
    try:return asyncio.run(execute(args))
    except KeyboardInterrupt:
        print('已中止当前会话。若写工具正在执行，请先查询结果，勿直接重复操作。',file=sys.stderr);return 130
    except Exception as exc:
        print('Agent 启动失败：'+str(exc),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
