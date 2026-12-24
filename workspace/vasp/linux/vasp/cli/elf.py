#!/usr/bin/env python3
"""07_elf: reuse 04_chgdiff ELFCAR, render using VESTA MCP."""
import argparse
import sys
from pathlib import Path
TOOLS_ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(TOOLS_ROOT),str(TOOLS_ROOT.parent)]
from core import project,run


def status(project_id):
    print(f'\n07_elf · {project_id}')
    root=project.local_project_root(project_id)
    for rid in run.list_runs(root,'elf'):
        m=run.read_manifest(run.run_path(root,'elf',rid))
        print(f'  {rid}: {m.get("status")}，来源 04_chgdiff/combined/{m.get("source_chgdiff_run")}')


def action(kind, project_id, selected, new_run=None, width=3200, height=2400):
    try:
        if kind=='prepare':
            from stages.elf import prepare
            result = prepare(project_id,selected,new_run)
            from postprocess.service import plot_result
            plotted = plot_result(project_id, 'elf', result['run_id'], options={'width':width,'height':height})
            result['plot_result'] = plotted
            if plotted['status'] != 'completed':
                print('ELFCAR 已准备，出图失败，可用 [2] 重试：'+plotted.get('error', '请查看出图记录'))
            return result
        from postprocess.service import plot_result
        result = plot_result(project_id, 'elf', selected, options={'width':width,'height':height})
        if result['status'] != 'completed':
            print('出图失败：'+result.get('error', '请查看出图记录'))
            return None
        return result
    except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
        print('操作失败：'+str(exc));return None


def main():
    p=argparse.ArgumentParser(description='07_elf：复用完整体系 ELFCAR，通过 VESTA MCP 出图，不提交计算')
    p.add_argument('project_id')
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--prepare',action='store_true');mode.add_argument('--render',action='store_true');mode.add_argument('--status',action='store_true')
    p.add_argument('--chgdiff-run',help='源 04_chgdiff/combined run，例如 run-001')
    p.add_argument('--run',help='新建或出图的 ELF run')
    p.add_argument('--width',type=int,default=3200);p.add_argument('--height',type=int,default=2400)
    p.add_argument('--advanced',action='store_true',help='使用原分步入口')
    a=p.parse_args()
    if project.sanitize_project_id(a.project_id)!=a.project_id:p.error('项目名无效')
    project.load(a.project_id)
    if a.prepare:
        prepared = action('prepare',a.project_id,a.chgdiff_run,a.run,a.width,a.height)
        return 0 if prepared and prepared.get('plot_result', {}).get('status') == 'completed' else 1
    runs=run.list_runs(project.local_project_root(a.project_id),'elf')
    current=a.run or (runs[-1] if runs else None)
    if a.render:
        if not current:
            print('没有当前 ELF run，请先准备输入。');return 1
        return 0 if action('render',a.project_id,current,width=a.width,height=a.height) else 1
    if not a.advanced and not getattr(a,'status',False):
        from cli.workflow_menu import menu
        def advanced():
            original=sys.argv[:]
            try:
                sys.argv=original+['--advanced']
                return main()
            finally:sys.argv=original
        return menu(a.project_id,'elf',advanced,{'width':a.width,'height':a.height,'source_run':a.chgdiff_run})
    status(a.project_id)
    if a.status:return 0
    while True:
        print('''
  07_elf 操作菜单
    [1] 从 04_chgdiff 完整体系复用 ELFCAR 并自动出图
    [2] VESTA MCP 二维切片出图（自动核对结构并选择共面切片）
    [3] 查看运行记录
    [0] 退出
''')
        try:
            choice=input('选择操作（默认 0）：').strip() or '0'
            if choice=='0':return 0
            if choice=='1':
                result=action('prepare',a.project_id,a.chgdiff_run,width=a.width,height=a.height)
                current=result['run_id'] if result else None
            elif choice=='2':
                if not current:
                    print('没有当前 ELF run，请先准备输入。')
                else:
                    print('当前 ELF：'+current)
                    action('render',a.project_id,current,width=a.width,height=a.height)
            elif choice=='3':status(a.project_id)
        except (EOFError,KeyboardInterrupt):return 0


if __name__=='__main__':sys.exit(main())
