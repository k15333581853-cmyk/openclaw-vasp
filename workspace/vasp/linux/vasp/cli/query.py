#!/usr/bin/env python3
"""JSON-only read interface. Does not submit, alter or download calculations."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from core import query, query_response as response


def main(argv=None):
    parser = argparse.ArgumentParser(description='只读查询项目、run、状态和结果；默认不联网')
    commands = parser.add_subparsers(dest='operation', required=True)
    commands.add_parser('projects', help='列出项目')
    runs = commands.add_parser('runs', help='列出明确项目的 run（可选阶段）')
    runs.add_argument('project')
    runs.add_argument('--stage')
    runs.add_argument('--component')
    for name in ('run', 'results'):
        command = commands.add_parser(name, help='查询明确的 run' if name=='run' else '列出结果')
        command.add_argument('project'); command.add_argument('stage'); command.add_argument('run_id')
        command.add_argument('--component')
        if name == 'run': command.add_argument('--refresh-remote', action='store_true', help='只读连接远端 PBS 核实；不回写记录')
    for command in commands.choices.values():
        command.add_argument('--detail',action='store_true',help='返回完整诊断字段（列表仍分页）')
        command.add_argument('--limit',type=int,default=20)
        command.add_argument('--offset',type=int,default=0)
    args = parser.parse_args(argv)
    try:
        response.options(args.detail,args.limit,args.offset)
        if args.operation == 'projects': result = query.list_projects()
        elif args.operation == 'runs': result = query.list_runs(args.project, args.stage, args.component)
        elif args.operation == 'results': result = query.list_results(args.project, args.stage, args.run_id, args.component)
        else: result = query.get_run(args.project, args.stage, args.run_id, args.component, args.refresh_remote)
        result=response.present(args.operation,result,args.detail,args.limit,args.offset)
    except (ValueError, OSError) as exc:
        print(json.dumps(dict(schema_version=1, error=dict(code=type(exc).__name__, message=str(exc))), ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get('refresh_status') in ('failed','unavailable') else 0


if __name__ == '__main__': sys.exit(main())
