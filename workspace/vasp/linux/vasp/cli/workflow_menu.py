"""Two-level menus shared by 01–08, preserving legacy advanced operations."""
import json
import re
from pathlib import Path
from core import project,run,workflow
from remote import workflow_runner as runner

TITLES={'opt':'优化并归档（不出图）','static':'静态计算并归档（不出图）','bader':'Bader 并输出文本分析',
    'chgdiff':'三体系差分计算并出图','dos':'DOS 计算并出图','band':'能带计算并出图','elf':'ELFCAR 准备并出图','cohp':'COHP 全流程并出图'}


def workflows(project_id,stage):
    root=project.local_project_root(project_id)
    relative='04_chgdiff/combined' if stage=='chgdiff' else '08_cohp/01_singlepoint' if stage=='cohp' else run.STAGE_DIRS[stage]
    return sorted((p for p in (root/relative).glob('run-*') if workflow.path(p).is_file()),key=lambda p:int(p.name[4:]))


def select_run(project_id,stage,only_workflow=False):
    root=project.local_project_root(project_id)
    relative='04_chgdiff/combined' if stage=='chgdiff' else '08_cohp/01_singlepoint' if stage=='cohp' else run.STAGE_DIRS[stage]
    choices=workflows(project_id,stage) if only_workflow else sorted((p for p in (root/relative).glob('run-*') if run.RUN_RE.fullmatch(p.name)),key=lambda p:int(p.name[4:]))
    if not choices:raise ValueError('没有可用 run')
    default=choices[-1].name
    value=input(f'目标 run（默认 {default}）：').strip() or default
    rid=value if value.startswith('run-') else f'run-{int(value):03d}'
    folder=runner.folder_for(project_id,stage,rid)
    if folder not in choices:raise ValueError('指定 run 不存在或没有流程记录')
    return folder


def bader_groups():
    elements=input('补充分析元素（基础结果始终含全部元素；留空不限定）：').split()
    ids=input('原子编号/范围（留空不限定，例如 1,3,5-8）：').strip()
    choice=input('追加邻近原子分析？[1/y/是=追加，0/n/否或回车=不追加]：').strip().lower()
    if choice not in ('','0','n','no','否','1','y','yes','是'):raise ValueError('邻近选择无效，请输入 1/y/是 或 0/n/否')
    neighbor=choice in ('1','y','yes','是')
    print('本次报告：全部元素基础统计'+(' + 邻近原子补充分析' if neighbor else '；未选择邻近分析'))
    if not elements and not ids and not neighbor:return None
    spec={'name':'selected'}
    if elements:spec['elements']=elements
    if ids:spec['atoms']=ids
    if neighbor:
        center=input('中心元素或原子编号（例如 Pd 或 73；多个用空格分隔）：').strip()
        if not center:center=input('中心原子编号：').strip()
        if re.fullmatch(r'[0-9,\s-]+',center):
            spec['center_atoms']=center
        else:
            from ase.data import atomic_numbers
            centers=center.split()
            if not centers or any(element not in atomic_numbers for element in centers):
                raise ValueError('中心请输入元素符号（如 Pd）或原子编号（如 73），不要混合输入')
            spec['center_elements']=centers
        mode=input('邻近判据 [1] 距离范围 [2] 最近 N 个（默认 1）：').strip() or '1'
        if mode=='1':spec['cutoff_angstrom']=float(input('距离阈值（Å）：'))
        elif mode=='2':spec['nearest_count']=int(input('每个中心最近的原子数 N：'))
        else:raise ValueError('无效邻近判据')
    return [spec]


def options_for(stage,context=None):
    options=dict(context or {})
    if stage=='dos':
        from postprocess.extractors.dos import collect_requests
        def ask(prompt,default=''):return input(f'{prompt}（默认 {default}）：').strip() or default
        requests=collect_requests(ask)
        if not requests:raise ValueError('未选择 DOS 分析内容，未创建计算')
        options['requests']=[(task,selections) for task,selections,_ in requests]
    elif stage=='cohp':
        from core.cohp import validate_pairs,lobsterin_text
        options['pairs']=input('原子对（如 73-51,73-41）：').strip()
        validate_pairs(options['pairs'],10**9)
        options['emin']=float(input('起始能量（默认 -5）：').strip() or '-5')
        options['emax']=float(input('结束能量（默认 5）：').strip() or '5')
        lobsterin_text([[1,2]],options['emin'],options['emax'])
    elif stage=='bader':options['groups']=bader_groups()
    elif stage=='opt' and not options.get('cif'):
        options['cif']=str(Path(input('源 CIF 路径：').strip()).expanduser().resolve())
    if stage in ('dos','band'):
        value=input('绘图能量范围（例如 -5 5；留空用默认）：').strip()
        if value:
            import math
            bounds=[float(v) for v in value.split()]
            if len(bounds)!=2 or not all(math.isfinite(v) for v in bounds) or bounds[0]>=bounds[1]:raise ValueError('无效能量范围')
            options['plot_options']={'energy_range':bounds}
    return options


def reprocess(project_id,stage):
    folder=select_run(project_id,stage)
    if workflow.busy(folder):raise RuntimeError('该 run 后台流程运行中，请先查看进度')
    with workflow.lock(folder):
        if stage=='bader':
            from postprocess.analysis.bader_analysis import analyze_run
            return analyze_run(folder,bader_groups())
        if stage in ('opt','static'):
            m=run.read_manifest(folder);remote=m.get('remote_directory') or m.get('remote_planned')
            from remote import workflow_jobs as jobs
            snapshot=jobs.inspect(remote,stage)
            if snapshot['active'] or not snapshot['normal_end'] or not snapshot['converged']:raise ValueError('计算未正常收敛完成，不能归档')
            return jobs.collect(folder,remote,['OUTCAR','CONTCAR']+(['CHGCAR'] if stage=='static' else []))
        if stage=='cohp':
            from core import cohp
            available=cohp.list_runs(project.local_project_root(project_id),'cohp')
            if not available:raise ValueError('没有第三步 COHP 结果')
            value=input(f'第三步 COHP run（默认 {available[-1]}）：').strip() or available[-1]
            if value not in available:raise ValueError('第三步 run 不存在')
            from postprocess.extractors.cohp import render_results
            return render_results(project_id,value)
        if stage=='dos':
            print('[1] 追加提取 111/113/114/115 并出图（不重新计算）\n[2] 用已有导出批次重绘\n[0] 返回')
            action=input('已有 DOS 结果操作（默认 1）：').strip() or '1'
            if action=='0':return {'status':'cancelled'}
            if action=='1':
                from postprocess.extractors.dos import collect_requests,extract
                def ask(prompt,default=''):return input(f'{prompt}（默认 {default}）：').strip() or default
                requests=collect_requests(ask)
                if not requests:return {'status':'cancelled'}
                print(f'追加提取目标：05_dos/{folder.name}；复用已有 DOSCAR，不提交 VASP。')
                ok=extract(project_id,folder.name,[(task,selections) for task,selections,_ in requests])
                if not ok:raise RuntimeError('追加提取或绘图失败，已保留现有数据；请查看本次日志')
                return {'status':'completed','source_run':folder.name,'mode':'additional_extraction'}
            if action!='2':raise ValueError('请选择 1 追加提取或 2 重绘')
        if stage=='band':
            print('[1] 用已有 211 数据重绘\n[2] 重新提取 211 并出图（不重新计算）\n[0] 返回')
            action=input('已有 Band 结果操作（默认 1）：').strip() or '1'
            if action=='0':return {'status':'cancelled'}
            if action not in ('1','2'):raise ValueError('请选择 1 重绘或 2 重新提取')
            if action=='2':
                plot_options=options_for('band').get('plot_options',{})
                from postprocess.extractors.band import extract
                print(f'重新提取目标：06_band/{folder.name}；复用已有能带结果，不提交 VASP。')
                exported=extract(project_id,folder.name,auto_plot=False)
                from postprocess.service import plot_result
                return plot_result(project_id,'band',folder.name,exported['name'],options=plot_options)
        from postprocess.service import plot_result
        batch=None
        if stage in ('dos','band'):
            choices=sorted(p.name for p in (folder/'output/vaspkit').glob('*') if p.is_dir())
            if not choices:raise ValueError('暂无导出批次；请先选择提取数据')
            print('可用批次：'+', '.join(choices))
            default=choices[0] if stage=='band' and len(choices)==1 else None
            batch=input(f'明确选择导出批次（默认 {default}）：' if default else '明确选择导出批次：').strip() or default
            if batch not in choices:raise ValueError('导出批次不存在')
        if stage=='band':
            return plot_result(project_id,stage,folder.name,batch,options=options_for('band').get('plot_options',{}))
        return plot_result(project_id,stage,folder.name,batch)


def menu(project_id,stage,advanced,context=None):
    if project.sanitize_project_id(project_id)!=project_id:raise ValueError('无效项目名')
    while True:
        print(f'\n{run.STAGE_DIRS[stage]} 主菜单\n[1] 一键{TITLES[stage]}\n[2] 查看任务和流程进度\n[3] 继续中断流程／重试失败步骤\n[4] 使用已有结果分析、归档或重绘\n[5] 高级分步操作（原菜单）\n[6] 停止后台流程并取消对应任务（保留数据）\n[0] 退出菜单，后台任务继续')
        if stage=='opt':print('[7] 从已结束但未收敛的 OPT 末态新建续算（继承原参数）')
        try:
            choice=input('选择操作（输入 0 退出；回车保留菜单）：').strip()
            if not choice:continue
            if choice in ('0','q','quit','exit'):return 0
            if choice=='1':runner.start(project_id,stage,options_for(stage,context))
            elif choice=='2':
                for folder in workflows(project_id,stage):
                    state=workflow.read(folder);active=workflow.busy(folder) or workflow.alive(state)
                    print(f"{folder.name}: {state['status']}，步骤 {state.get('current_step')}，后台运行={active}，记录 {workflow.path(folder)}")
                    if state.get('error'):print(state['error'])
                    if state.get('remote_snapshot'):print(json.dumps(state['remote_snapshot'],ensure_ascii=False))
                    progress=run.log_dir(folder)/'pipeline/progress.json'
                    if progress.is_file():print(progress.read_text())
                    if state['status'] in ('starting','running') and not active:print('后台进程已退出，可选择 [3] 恢复原流程')
                if not workflows(project_id,stage):print('暂无新流程记录；历史任务请进入 [5] 查询')
            elif choice=='3':runner.launch(select_run(project_id,stage,True))
            elif choice=='4':print(json.dumps(reprocess(project_id,stage),ensure_ascii=False,indent=2,default=str))
            elif choice=='5':advanced()
            elif choice=='7' and stage=='opt':
                source=select_run(project_id,stage)
                print(f'将以 {source.name} 的 CONTCAR 新建 run，继承原 INCAR/KPOINTS/POTCAR，不覆盖来源；准备成功后自动提交。')
                runner.start(project_id,stage,{'continue_from':source.name})
            elif choice=='6':
                folder=select_run(project_id,stage,True)
                if input(f'确认取消 {folder.name} 对应流程及任务？[y/N]：').strip().lower()=='y':
                    from remote.workflow_control import stop_and_cancel
                    print(stop_and_cancel(folder))
            else:print('未识别选项')
        except (ValueError,OSError,RuntimeError) as exc:print('操作未完成：'+str(exc))
        except EOFError:
            print('终端输入已结束，退出菜单；已启动的后台流程继续。可重新运行同一命令查看进度。')
            return 0
        except KeyboardInterrupt:
            print('已退出菜单，后台流程继续。')
            return 0
