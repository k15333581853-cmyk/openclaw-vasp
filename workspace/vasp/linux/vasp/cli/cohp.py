#!/usr/bin/env python3
"""08_cohp three-component menu; prepare all inputs for each component."""
import argparse
import sys
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BASE),str(BASE.parent)]
from core import project,run,cohp


def status(project_id):
    root=project.local_project_root(project_id)
    print(f'\n08_cohp · {project_id}')
    for component in cohp.COMPONENTS:
        print('  '+cohp.component_name(component))
        available=cohp.list_runs(root,component)
        if not available:print('    尚无 run')
        for rid in available:
            p=cohp.run_path(root,component,rid)
            if run.manifest_path(p).is_file():
                m=run.read_manifest(p);print(f'    {rid}: {m.get("status")}，依赖 {m.get("dependencies",[])}')
            else:print(f'    {rid}: 缺少 run.json')
            progress=run.log_dir(p)/'pipeline/progress.json'
            if progress.is_file():
                import json
                state=json.loads(progress.read_text())
                print('      全流程：'+str(state.get('stage'))+'；更新：'+str(state.get('updated_at')))
                if state.get('error'):print('      错误：'+state['error'])


def prepare_inputs(project_id,opt_run=None,run_id=None):
    from stages.cohp import prepare
    try:return prepare(project_id,opt_run,run_id)
    except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
        print('准备失败：'+str(exc));return None


def prepare_second(project_id,source=None,pairs=None,emin=-5,emax=5,run_id=None):
    from stages.cohp import prepare_cohp
    try:return prepare_cohp(project_id,source,pairs,emin,emax,run_id)
    except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
        print('准备失败：'+str(exc));return None


def main():
    p=argparse.ArgumentParser(description='08_cohp：两次单点计算与第三步 LOBSTER')
    p.add_argument('project_id')
    mode=p.add_mutually_exclusive_group();mode.add_argument('--status',action='store_true');mode.add_argument('--prepare',action='store_true');mode.add_argument('--prepare-cohp',action='store_true');mode.add_argument('--submit',action='store_true');mode.add_argument('--lobster',action='store_true');mode.add_argument('--prepare-lobster',action='store_true')
    p.add_argument('--component',choices=['singlepoint','second'],default='singlepoint')
    p.add_argument('--second-run',help='第三步来源第二次单点 run')
    p.add_argument('--singlepoint-run',help='第二步来源单点 run')
    p.add_argument('--pairs',help='原子对，例如 73-1,73-2；编号从 1 开始')
    p.add_argument('--emin',type=float,default=-5)
    p.add_argument('--emax',type=float,default=5)
    p.add_argument('--opt-run',help='明确指定源优化 run，例如 run-001')
    p.add_argument('--run',help='新建的当前子阶段 run；不填则自动分配')
    p.add_argument('--advanced',action='store_true',help='使用原分步入口')
    a=p.parse_args()
    if project.sanitize_project_id(a.project_id)!=a.project_id:p.error('项目名无效')
    if (a.submit or a.lobster) and not a.run:p.error('提交必须明确指定 --run')
    if a.prepare_lobster and not a.pairs:p.error('--prepare-lobster 需要 --pairs')
    try:project.load(a.project_id)
    except (OSError,ValueError) as exc:p.error(str(exc))
    if a.prepare_lobster:
        from stages.cohp import prepare_lobster
        try:prepare_lobster(a.project_id,a.second_run,a.pairs,a.emin,a.emax,a.run)
        except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
            print('准备失败：'+str(exc));return 1
        return 0
    if a.submit or a.lobster:
        from remote.cohp_submit import submit
        try:submit(a.project_id,'cohp' if a.lobster else a.component,a.run,lobster=a.lobster)
        except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
            print('提交失败：'+str(exc));return 1
        return 0
    if a.prepare_cohp:return 0 if prepare_second(a.project_id,a.singlepoint_run,a.pairs,a.emin,a.emax,a.run) else 1
    if a.prepare:return 0 if prepare_inputs(a.project_id,a.opt_run,a.run) else 1
    if not a.advanced and not getattr(a,'status',False):
        from cli.workflow_menu import menu
        def advanced():
            original=sys.argv[:]
            try:
                sys.argv=original+['--advanced']
                return main()
            finally:sys.argv=original
        return menu(a.project_id,'cohp',advanced,{'opt_run':a.opt_run})
    status(a.project_id)
    if a.status:return 0
    root=project.local_project_root(a.project_id)
    current={c:(cohp.list_runs(root,c)[-1] if cohp.list_runs(root,c) else None) for c in cohp.COMPONENTS}
    while True:
        print('''
  08_cohp 操作菜单
    [1] 一键计算 COHP（两次单点 → LOBSTER → 提取与绘图）
    [3] 查看运行记录及全流程进度
    [4] 单独准备第一次单点
    [5] 提交当前第一次单点
    [6] 单独准备第二次单点
    [7] 提交当前第二次单点
    [8] 单独准备 LOBSTER（选择原子对和能量）
    [9] 提交当前 LOBSTER
    [10] 提取当前 LOBSTER 结果并出图
    [0] 退出（后台流程继续运行）
''')
        try:
            choice=input('选择操作（默认 0）：').strip() or '0'
            if choice=='0':return 0
            if choice=='1':
                from remote.cohp_start import start
                pairs=input('原子对（如 73-1,73-2）：').strip()
                emin=float(input('起始能量（默认 -5）：').strip() or '-5')
                emax=float(input('结束能量（默认 5）：').strip() or '5')
                try:start(a.project_id,pairs,emin,emax,a.opt_run)
                except (OSError,ValueError,RuntimeError,TimeoutError) as exc:print('启动失败：'+str(exc))
            elif choice=='3':status(a.project_id)
            elif choice in ('4','5','6','7','8','9','10'):
                from core import workflow
                from cli.workflow_menu import workflows
                if any(workflow.busy(p) for p in workflows(a.project_id,'cohp')):
                    raise ValueError('COHP 后台流程运行中，请通过主菜单查看进度，避免交叉操作')
                if choice=='4':
                    result=prepare_inputs(a.project_id,a.opt_run)
                    current['singlepoint']=result['run_id'] if result else None
                elif choice=='6':
                    if not current['singlepoint']:raise ValueError('没有当前第一次单点')
                    result=prepare_second(a.project_id,current['singlepoint'])
                    current['second']=result['run_id'] if result else None
                elif choice=='8':
                    if not current['second']:raise ValueError('没有当前第二次单点')
                    from stages.cohp import prepare_lobster
                    pairs=input('原子对：').strip()
                    emin=float(input('起始能量（默认 -5）：').strip() or '-5')
                    emax=float(input('结束能量（默认 5）：').strip() or '5')
                    current['cohp']=None
                    result=prepare_lobster(a.project_id,current['second'],pairs,emin,emax)
                    current['cohp']=result['run_id']
                elif choice=='10':
                    if not current['cohp']:raise ValueError('没有当前 LOBSTER run')
                    from postprocess.extractors.cohp import extract
                    extract(a.project_id,current['cohp'])
                else:
                    key={'5':'singlepoint','7':'second','9':'cohp'}[choice]
                    if not current[key]:raise ValueError('没有当前子阶段 run')
                    from remote.cohp_submit import submit
                    submit(a.project_id,key,current[key],lobster=key=='cohp')

            else:print('未识别选项。')
        except (ValueError,OSError,RuntimeError) as exc:print('操作失败：'+str(exc))
        except (EOFError,KeyboardInterrupt):return 0


if __name__=='__main__':sys.exit(main())
