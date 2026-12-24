#!/usr/bin/env python3
"""06_band preparation, extraction and cancellation menu."""
import argparse
import re
import sys
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parents[1]
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
if str(TOOLS_ROOT.parent) not in sys.path:
    sys.path.insert(0,str(TOOLS_ROOT.parent))
from core import project, run


def show_status(project_id):
    data = project.load(project_id)
    root = project.local_project_root(project_id)
    print(f'\n06_band · {project_id}')
    print(f'  本地: {run.stage_path(root, "band")}')
    print(f'  远端: {data["remote_root"].rstrip("/")}/06_band')
    runs = run.list_runs(root, 'band')
    if not runs:
        print('  尚无计算 run；可选择 [1] 自动使用最新静态自洽 run 准备输入。')
    else:
        for run_id in runs:
            folder = run.run_path(root, 'band', run_id)
            if run.manifest_path(folder).is_file():
                manifest = run.read_manifest(folder)
                print(f'  {run_id}: {manifest.get("status", "unknown")}  job_id={manifest.get("job_id")}')
            else:
                print(f'  {run_id}: 缺少 run.json')


def remote_status(project_id,selected=None):
    from remote.band_status import status
    try:
        status(project_id,selected)
        return True
    except (OSError,ValueError,RuntimeError,TimeoutError) as exc:
        print('远端状态查询失败：'+str(exc));return False


def prepare_inputs(project_id, static_run=None, run_id=None):
    from stages.band import prepare
    try:
        return prepare(project_id, static_run, run_id)
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f'准备失败：{exc}')
        return False


def extract_results(project_id, run_id):
    from postprocess.extractors.band import extract
    try:
        result = extract(project_id, run_id)
        plotted = result.get('plot_result', {})
        if plotted.get('status') == 'failed':
            print('数据已提取，出图失败：'+plotted.get('error', '请查看绘图记录'))
            return False
        return True
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f'提取失败：{exc}')
        return False


def cancel_run(project_id, run_id):
    from remote.band_cancel import cancel
    try:
        return cancel(project_id, run_id)
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f'取消/清理失败：{exc}')
        return False


def submit_run(project_id, run_id):
    from remote.band_submit import submit
    try:
        submit(project_id, run_id)
        return True
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f'提交失败：{exc}')
        return False


def normalize_run(value):
    """Accept 2, 002 or run-002 while keeping one canonical run identity."""
    match=re.fullmatch(r'(?:run-)?(\d+)',value.strip())
    if not match or int(match[1])<1:
        raise argparse.ArgumentTypeError('run 编号应为 2、002 或 run-002')
    return f'run-{int(match[1]):03d}'


def latest_run(project_id,stage):
    available=run.list_runs(project.local_project_root(project_id),stage)
    return available[-1] if available else None


def operate_current(project_id,selected,operation):
    if not selected:
        print('没有当前 Band run；请先用 [1] 准备，不会改用之前的旧 run。')
        return False
    folder=run.run_path(project.local_project_root(project_id),'band',selected)
    try:
        manifest=run.read_manifest(folder)
    except (OSError,ValueError) as exc:
        print(f'当前 Band {selected} 不可用：{exc}；不会改用其他 run。')
        return False
    print(f'当前操作：06_band/{selected}；来源静态：{manifest.get("source_static_run","见运行记录")}')
    if operation=='submit':
        if manifest.get('status')!='prepared' or manifest.get('job_id'):
            print('当前 run 不是未提交的 prepared 状态；请先 [1] 准备新计算，不重复提交旧任务。')
            return False
        return submit_run(project_id,selected)
    if operation=='extract':return extract_results(project_id,selected)
    return cancel_run(project_id,selected)


def main():
    parser=argparse.ArgumentParser(description='06_band：默认自动使用最新静态 run 和当前 Band run')
    parser.add_argument('project_id',help='workspaces 下的项目名，例如 Ru')
    parser.add_argument('--status',action='store_true',help='查询当前 Band 的 PBS 状态、结果文件和电子迭代')
    parser.add_argument('--submit',action='store_true',help='提交当前 prepared Band run')
    parser.add_argument('--cancel',action='store_true',help='取消当前 run，再分别询问删除远端/本地目录')
    parser.add_argument('--extract',action='store_true',help='VASPKIT 21→211 提取当前 run')
    parser.add_argument('--prepare',action='store_true',help='准备新输入，不提交计算')
    parser.add_argument('--static-run',type=normalize_run,help='可选源静态编号；默认自动扫描最新已收敛结果，支持 002/2/run-002')
    parser.add_argument('--run',type=normalize_run,help='可选目标编号；准备时为新 run，其他操作默认当前最新 Band run')
    parser.add_argument('--advanced',action='store_true',help='使用原分步入口')
    args=parser.parse_args()
    if sum([args.status,args.prepare,args.extract,args.cancel,args.submit])>1:parser.error('每次只能选择一个操作')
    if project.sanitize_project_id(args.project_id)!=args.project_id:parser.error('项目名不可包含路径或特殊符号')
    try:show_status(args.project_id)
    except (OSError,ValueError) as exc:parser.error(str(exc))
    if args.status:return 0 if remote_status(args.project_id,args.run) else 1
    source=args.static_run or latest_run(args.project_id,'static')
    current=args.run or latest_run(args.project_id,'band')
    def prepare_new(new_run=None):
        nonlocal current,source
        source=args.static_run
        print(f'源静态：{source if source else "自动扫描最新已收敛结果"}；Band 编号自动核对本地和远端。')
        result=prepare_inputs(args.project_id,source,new_run)
        if not result:
            current=None;print('本次准备失败，没有切换到之前的 Band run。');return False
        current=result['run_id']
        source=result.get('source_static_run',source)
        print(f'本次 Band：06_band/{current}；接下来选择 [2] 即可提交。')
        return True
    if args.prepare:return 0 if prepare_new(args.run) else 1
    for flag,operation in [(args.submit,'submit'),(args.extract,'extract'),(args.cancel,'cancel')]:
        if flag:return 0 if operate_current(args.project_id,current,operation) else 1
    if not args.advanced and not getattr(args,'status',False):
        from cli.workflow_menu import menu
        def advanced():
            original=sys.argv[:]
            try:
                sys.argv=original+['--advanced']
                return main()
            finally:sys.argv=original
        return menu(args.project_id,'band',advanced,{'source_run':args.static_run})
    while True:
        print(f'\n当前 Band run：{current or "尚未准备"}；源静态：{source or "自动扫描"}')
        print("""
  06_band 操作菜单
    [1] 自动扫描可用静态结果、分配 Band 编号并准备（VASPKIT 3→302）
    [2] 提交当前 Band run
    [3] 查看当前 Band 远端状态（PBS / 结果文件 / 电子迭代）
    [4] 提取当前 Band 结果并自动出图（VASPKIT 21→211）
    [5] 取消当前 Band，并询问是否删除该 run 的远端/本地目录
    [0] 退出
""")
        try:
            choice=input('选择操作（默认 0）：').strip() or '0'
            if choice in ('0','q','quit','exit'):return 0
            if choice=='1':prepare_new()
            elif choice=='3':
                if current:remote_status(args.project_id,current)
                else:print('没有当前 Band run，请先准备。')
            elif choice in ('2','4','5'):
                operation={'2':'submit','4':'extract','5':'cancel'}[choice]
                operate_current(args.project_id,current,operation)
                if current and not run.run_path(project.local_project_root(args.project_id),'band',current).is_dir():
                    current=None
            else:print('未识别选项。')
        except (EOFError,KeyboardInterrupt):return 0


from core.workflow import guarded
for _operation in ['submit_run', 'extract_results', 'cancel_run']:
    globals()[_operation]=guarded(globals()[_operation],lambda project_id,run_id:run.run_path(project.local_project_root(project_id),'band',run_id))


if __name__=='__main__':sys.exit(main())
