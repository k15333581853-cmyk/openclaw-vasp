"""Render an OPT snapshot without turning submission steps into completion %."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def local_time(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(
            ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S（北京时间）')
    except (ValueError, AttributeError):
        return '未取得'


def build_opt_card(info, interval_minutes=1, notes=None):
    if info['stage'] != 'opt' or info.get('component') is not None:
        raise ValueError('此卡片只处理明确 OPT run')
    calc = info['calculation']
    fresh = (info.get('refresh_status') == 'completed' and calc.get('verified') is True
             and calc.get('freshness') == 'current')
    status = calc.get('status') if fresh else 'unknown'
    complete = (fresh and status == 'completed' and calc.get('normal_end') is True
                and calc.get('converged') is True)
    folder = Path(info['paths']['local'])
    archived = complete and all((folder/'output'/name).is_file() and (folder/'output'/name).stat().st_size
                                for name in ('OUTCAR', 'CONTCAR'))
    labels = {'running': '运行中，尚未确认离子收敛', 'queued': '排队中',
              'held': '队列挂起', 'waiting': '队列等待', 'suspended': '队列暂停',
              'exiting': '正在退出，尚未核验收敛', 'active': '任务活动中',
              'unconverged': '已结束但未达到离子收敛', 'failed': '计算失败，保留现场',
              'cancelled': '已取消', 'incomplete': '队列中未匹配到任务，结果尚不完整',
              'unknown': '当前状态未知；不要依据旧快照判断'}
    state = ('已收敛并完成结果归档' if archived else '已收敛，等待核对本地归档') if complete else labels.get(status, status)
    snapshot = info.get('remote_snapshot') or {}
    progress = snapshot.get('progress') or {}
    job_known = bool(calc.get('job_id'))
    suffix = info.get('title_suffix', '')
    job_label = '运行中' if status == 'running' else state
    details = []
    if fresh:
        completed = progress.get('completed_ionic_steps')
        if completed is not None:
            details.append(f'已完成 {completed} 个离子步')
        if progress.get('electronic_iteration') is not None:
            details.append(f'{progress.get("electronic_algorithm") or ""} 电子迭代 {progress["electronic_iteration"]}')
        if progress.get('last_ionic_free_energy_ev') is not None:
            details.append(f'最近离子步能量 {progress["last_ionic_free_energy_ev"]:.6f} eV')
    status_line = '，'.join(['运行中' if status == 'running' else state] + details)
    lines = [f"**OPT 结构优化 — {info['project']}{suffix}**", '',
             f"- [{'x' if job_known else ' '}] CIF 入库 + 建项目 + plan",
             f"- [{'x' if job_known else ' '}] 提交 Job **{calc.get('job_id') or '未取得'}**（{job_label}）",
             f"- [x] 巡检自动化已建（约每 {interval_minutes:g} 分钟）",
             f"- [{'x' if archived else ' '}] 等待离子收敛 → 归档 OUTCAR/CONTCAR", '',
             f'**当前状态**：{status_line}',
             f"远端：`{info['paths'].get('remote') or '未知'}`　核实：{local_time(calc.get('checked_at'))}"]
    if not fresh:
        lines.insert(-2, '本次查询未获得可靠实时状态，不沿用旧步数。')
    if notes:
        lines += ['', notes]
    plan = [
        dict(step='解析 CIF 并入库 00_source', status='completed' if job_known else 'pending'),
        dict(step='创建项目并确认 remote_root', status='completed' if job_known else 'pending'),
        dict(step='plan 本地检查', status='completed' if job_known else 'pending'),
        dict(step='start：准备 run、上传、qsub', status='completed' if job_known else 'pending'),
        # Pending means this outcome has not been achieved, even while PBS runs.
        dict(step='等待离子收敛并核对归档产物', status='completed' if archived else 'pending'),
    ]
    return dict(markdown='\n'.join(lines), plan=plan, calculation_status=status,
                calculation_complete=bool(archived), checked_at=calc.get('checked_at'),
                progress=progress if fresh else None)
