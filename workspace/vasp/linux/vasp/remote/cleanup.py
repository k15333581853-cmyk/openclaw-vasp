"""受控删除一个计算 run:默认归档(可逆),清除不可逆且必须带清单确认。

删除单位 = 一个 run-NNN 目录:
    本地  workspaces/<项目>/<阶段目录>[/<component>]/run-NNN
    远端  <remote_root>/<阶段目录>[/<component>]/run-NNN

固定顺序,任何一步不通过就停:
    身份校验 → 停止围栏 → 远端检查(PBS 队列/裸进程/写入) → 下游依赖 → 有效结果 → 清单 → 归档或清除

归档 = 移动到 99_archive/<阶段>-run-NNN-<时间戳>/,数据仍是同一份,可移回原位。
清除 = 删除归档目录,不可逆,必须带清单 token 确认。

永远不允许:删阶段目录、删项目目录、删 00_models/、删 .run/ 管理记录。
"""

import json
import os
import shutil
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from core import project, query, run as run_module, workflow

ARCHIVE_DIR = '99_archive'
RESULT_FILES = ('OUTCAR', 'CONTCAR', 'CHGCAR', 'WAVECAR', 'DOSCAR', 'EIGENVAL',
                'ELFCAR', 'CHGDIFF.vasp', 'ACF.dat', 'COHPCAR.lobster', 'ICOHPLIST.lobster')
INVENTORY_LIMIT = 300
FATAL = {'missing_record', 'invalid_record', 'identity_mismatch', 'unsafe_record',
         'invalid_record_field', 'invalid_remote_path', 'workflow_identity_mismatch'}
PURGE_RECENT_WRITE_SECONDS = 120

REMOTE_BODY = r'''
import json, os, re, shutil, subprocess, time
from pathlib import Path


def qstat_jobs():
    q = subprocess.run(['qstat', '-f'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=25)
    if q.returncode != 0:
        raise RuntimeError('PBS 查询失败,队列状态未知')
    jobs = []
    for block in re.split(r'(?m)^Job Id:\s*', q.stdout)[1:]:
        joined = re.sub(r'\n\t', '', block)
        work = re.search(r'PBS_O_WORKDIR=([^,\s]+)', joined)
        state = re.search(r'job_state\s*=\s*(\S+)', block)
        jobs.append((block.splitlines()[0].strip(),
                     work.group(1) if work else None,
                     state.group(1) if state else '?'))
    return jobs


def jobs_for(path):
    target = str(path)
    return [dict(job_id=jid, queue_state=st) for jid, work, st in qstat_jobs()
            if work and (work == target or work.startswith(target + '/'))]


def cwd_processes(path):
    """qstat 只管 PBS 作业;这里再查有没有裸进程把工作目录放在这里。"""
    target = str(path)
    found = []
    try:
        entries = list(Path('/proc').iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            cwd = os.readlink(entry / 'cwd')
        except OSError:
            continue
        if cwd == target or cwd.startswith(target + '/'):
            try:
                cmd = (entry / 'cmdline').read_bytes().replace(b'\x00', b' ').decode(errors='replace').strip()[:200]
            except OSError:
                cmd = ''
            found.append(dict(pid=int(entry.name), cwd=cwd, cmd=cmd))
    return found


def inventory(path):
    p = Path(path)
    if not p.is_dir():
        return dict(exists=False, files=0, bytes=0, dirs=0, newest_mtime=0.0)
    files = 0
    total = 0
    dirs = 0
    newest = 0.0
    for root, dirnames, filenames in os.walk(p):
        dirs += len(dirnames)
        for name in filenames:
            try:
                st = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            files += 1
            total += st.st_size
            newest = max(newest, st.st_mtime)
    return dict(exists=True, files=files, bytes=total, dirs=dirs, newest_mtime=newest)


def symlink_free(path):
    p = Path(path)
    if p.is_symlink():
        return False
    for root, dirnames, filenames in os.walk(p):
        for name in dirnames + filenames:
            if os.path.islink(os.path.join(root, name)):
                return False
    return True
'''

REMOTE_CHECK = r'''
def main():
    target = Path(run_path)
    first = inventory(target)
    time.sleep(2)
    second = inventory(target)
    return dict(path=str(target), exists=target.is_dir(),
                symlink_free=symlink_free(target) if target.is_dir() else True,
                inventory=second,
                pbs_jobs=jobs_for(target),
                bare_processes=cwd_processes(target) if target.is_dir() else [],
                write_activity=dict(sampled_seconds=2,
                                    newest_mtime_first=first.get('newest_mtime') or 0.0,
                                    newest_mtime_second=second.get('newest_mtime') or 0.0,
                                    changed=bool((second.get('newest_mtime') or 0.0) > (first.get('newest_mtime') or 0.0))))


print('__CLEANUP_CHECK__' + json.dumps(main(), ensure_ascii=False))
'''

REMOTE_ACTION = r'''
def main():
    target = Path(run_path)
    dest = Path(archive_path)
    result = dict(mode=mode, target=str(target), dest=str(dest))
    if not target.is_dir():
        result['action'] = 'missing'
        return result
    if not symlink_free(target):
        result['action'] = 'refused'
        result['reason'] = '目标目录含符号链接,拒绝删除'
        return result
    # 动作前再核对一次队列和裸进程,避免检查与执行之间被重新提交。
    jobs = jobs_for(target)
    if jobs:
        result['action'] = 'refused'
        result['reason'] = '仍有 PBS 任务占用该目录'
        result['pbs_jobs'] = jobs
        return result
    procs = cwd_processes(target)
    if procs:
        result['action'] = 'refused'
        result['reason'] = '仍有进程在该目录中运行'
        result['bare_processes'] = procs
        return result
    if mode == 'archive':
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            result['action'] = 'refused'
            result['reason'] = '归档目标已存在'
            return result
        try:
            os.rename(target, dest)
        except OSError:
            shutil.move(str(target), str(dest))
        result['action'] = 'archived'
        result['moved_to'] = str(dest)
        return result
    if mode == 'purge':
        shutil.rmtree(target)
        result['action'] = 'purged'
        return result
    result['action'] = 'refused'
    result['reason'] = '未知模式'
    return result


print('__CLEANUP_ACTION__' + json.dumps(main(), ensure_ascii=False))
'''


def _stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _archive_id(stage_dir, component, run_id, stamp):
    parts = [stage_dir] + ([component] if component else []) + [run_id]
    return '-'.join(parts) + '-' + stamp


def _inventory(folder):
    """只读盘点目录:文件数、字节数、逐条(相对路径,大小)。"""
    folder = Path(folder)
    files = 0
    total = 0
    dirs = 0
    entries = []
    for root, dirnames, filenames in os.walk(folder):
        dirs += len(dirnames)
        for name in filenames:
            path = Path(root) / name
            try:
                size = path.lstat().st_size
            except OSError:
                size = 0
            files += 1
            total += size
            entries.append((str(path.relative_to(folder)), size))
    entries.sort()
    return dict(files=files, bytes=total, dirs=dirs, entries=entries)


def _token(local_path, remote_path, entries):
    payload = json.dumps(dict(local=str(local_path), remote=str(remote_path),
                              entries=[[p, s] for p, s in entries]),
                         ensure_ascii=False, sort_keys=True)
    return sha256(payload.encode()).hexdigest()[:16]


def _record_path(project_id):
    """删除记录落项目级 .run/logs/:run 目录消失后记录要留下。"""
    root = project.local_project_root(project_id)
    return root / '.run' / 'logs' / 'deletions.jsonl'


def _append_record(project_id, record):
    path = _record_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    return str(path)


def _dependents(root, stage_dir, component, run_id):
    """找出依赖本次 run 的其他 run:删上游会断下游。"""
    target = f'{stage_dir}/{component}/{run_id}' if component else f'{stage_dir}/{run_id}'
    found = []
    for manifest in sorted(root.glob('*/**/.run/run.json')):
        folder = manifest.parent.parent
        if ARCHIVE_DIR in folder.parts:
            continue
        try:
            metadata = json.loads(manifest.read_text())
        except (OSError, ValueError):
            continue
        warnings = []
        try:
            upstream = query._upstream(metadata, warnings)
        except Exception:
            continue
        for item in upstream:
            if item.get('reference') != target:
                continue
            found.append(dict(stage=metadata.get('stage'), component=metadata.get('component'),
                              run=metadata.get('run_id'), path=str(folder),
                              reference=item.get('reference'), recorded_in=item.get('recorded_in')))
    return found


def _result_files(folder):
    output = Path(folder) / 'output'
    if not output.is_dir():
        return []
    found = []
    for name in RESULT_FILES:
        path = output / name
        try:
            if path.is_file() and path.stat().st_size > 0:
                found.append(dict(name=name, bytes=path.stat().st_size))
        except OSError:
            continue
    return found


def _remote_call(script, marker, timeout=180):
    from remote.workflow_jobs import remote_call
    return remote_call(script, marker=marker, timeout=timeout)


def _remote_script(body, **values):
    """远端脚本用 repr 注入常量,避免模板占位符和 Python 大括号打架。"""
    head = ''.join(f'{key} = {value!r}\n' for key, value in values.items())
    return head + REMOTE_BODY + body


def _resolve(project_id, stage, run_id, component, mode, archive_id):
    """定位要处理的目录,并把身份核对到元数据上。"""
    root = project.local_project_root(project_id)
    if not root.is_dir():
        raise FileNotFoundError('项目不存在：' + project_id)
    data = project.load(project_id)
    remote_root = data.get('remote_root')
    if not isinstance(remote_root, str) or not remote_root:
        raise ValueError('project.json 缺少 remote_root,无法定位远端目录')
    if mode == 'archive':
        info = query.get_run(project_id, stage, run_id, component, refresh_remote=False)
        fatal = [w for w in info['warnings'] if w.get('code') in FATAL]
        if fatal:
            raise ValueError('run 记录或远端目录不可信,拒绝删除：'
                             + '; '.join(w.get('message', '') for w in fatal))
        folder = Path(info['paths']['local'])
        remote = info['paths']['remote']
        metadata = run_module.read_manifest(folder)
        if metadata.get('project_id') not in (None, project_id):
            raise ValueError('run 元数据与所选项目不一致')
        if metadata.get('run_id') not in (None, run_id):
            raise ValueError('run 元数据与所选 run 不一致')
        return dict(root=root, folder=folder, remote=remote, metadata=metadata,
                    remote_root=remote_root, stage_dir=info['stage_directory'],
                    component=component, run_id=run_id, archive_id=None)
    if not archive_id or '/' in archive_id or archive_id.startswith('.'):
        raise ValueError('清除归档必须明确指定 archive_id')
    folder = root / ARCHIVE_DIR / archive_id
    if not folder.is_dir():
        raise FileNotFoundError('归档目录不存在：' + str(folder))
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError('归档目录不能通过软链接重定向')
    metadata = run_module.read_manifest(folder)
    if metadata.get('project_id') not in (None, project_id):
        raise ValueError('归档目录不属于该项目')
    remote = str(Path(remote_root) / ARCHIVE_DIR / archive_id)
    return dict(root=root, folder=folder, remote=remote, metadata=metadata,
                remote_root=remote_root, stage_dir=metadata.get('stage'),
                component=metadata.get('component'), run_id=metadata.get('run_id'),
                archive_id=archive_id)


def _check_remote(remote_path):
    if not remote_path:
        return dict(available=False, reason='没有可信的远端目录,未连接服务器')
    try:
        result = _remote_call(_remote_script(REMOTE_CHECK, run_path=remote_path),
                               marker='__CLEANUP_CHECK__')
    except Exception as exc:
        return dict(available=False, reason='远端检查失败：' + str(exc))
    result['available'] = True
    result['checked_at'] = run_module.now()
    return result


def delete_run(project_id, stage=None, run_id=None, component=None, mode='archive',
               confirm=None, force_results=False, stop_first=False, dry_run=False,
               archive_id=None):
    """受控删除一个 run:默认归档到 99_archive,清除需带清单 token。"""
    if mode not in ('archive', 'purge'):
        raise ValueError('mode 必须是 archive 或 purge')
    target = _resolve(project_id, stage, run_id, component, mode, archive_id)
    folder = target['folder']
    if mode == 'archive':
        if not run_module.RUN_RE.fullmatch(str(target['run_id'] or '')):
            raise ValueError('只允许删除 run-NNN 目录')
        if folder.name != target['run_id']:
            raise ValueError('目标目录与 run 编号不一致')
        expected = target['root'] / target['stage_dir']
        if target['component']:
            expected = expected / target['component']
        expected = expected / target['run_id']
        if folder.resolve() != expected.resolve():
            raise ValueError('目标路径与所选项目/阶段/run 不一致')
        target['archive_id'] = _archive_id(target['stage_dir'], target['component'],
                                           target['run_id'], _stamp())
    if folder.is_symlink():
        raise ValueError('目标目录是符号链接,拒绝删除')
    for path in folder.rglob('*'):
        if path.is_symlink():
            raise ValueError('目标目录内含符号链接,拒绝删除')

    receipt = dict(status='planned', project=project_id, stage=target['stage_dir'],
                   component=target['component'], run=target['run_id'], mode=mode,
                   archive_id=target['archive_id'],
                   target=dict(local=str(folder), remote=target['remote']),
                   checks={}, warnings=[])

    # 停止围栏:还在跑的本地流程必须先停,否则删完它可能又把任务提交出去。
    state = {}
    if workflow.path(folder).is_file():
        try:
            state = workflow.read(folder)
        except (OSError, ValueError):
            state = {}
    worker_alive = workflow.alive(state) if state else False
    receipt['checks']['worker_alive'] = worker_alive
    receipt['checks']['workflow_status'] = state.get('status')
    if worker_alive or state.get('status') == 'running':
        if not stop_first:
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = ('本地后台流程仍在运行,先停止该流程再删除;'
                                         '或带 stop_first=true 由本入口先停后删')
            return receipt
        from remote.workflow_control import stop_and_cancel
        results = stop_and_cancel(folder)
        receipt['checks']['stop_results'] = results
        if any(r.get('status') == 'failed' for r in results):
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = '停止流程未全部成功,拒绝删除'
            return receipt

    remote_check = _check_remote(target['remote'])
    receipt['checks']['remote'] = remote_check
    if not remote_check.get('available'):
        receipt['status'] = 'blocked'
        receipt['blocked_reason'] = remote_check.get('reason', '远端状态未知,拒绝删除')
        return receipt
    if not remote_check.get('symlink_free', True):
        receipt['status'] = 'blocked'
        receipt['blocked_reason'] = '远端目录含符号链接,拒绝删除'
        return receipt
    pbs_jobs = remote_check.get('pbs_jobs') or []
    receipt['checks']['pbs_jobs'] = pbs_jobs
    if pbs_jobs:
        receipt['status'] = 'blocked'
        receipt['blocked_reason'] = '该 run 仍有 PBS 任务在队列中,拒绝删除'
        return receipt
    bare = remote_check.get('bare_processes') or []
    receipt['checks']['bare_processes'] = bare
    if bare:
        receipt['status'] = 'blocked'
        receipt['blocked_reason'] = '该 run 目录仍有进程在运行,拒绝删除'
        return receipt
    if remote_check.get('write_activity', {}).get('changed'):
        receipt['warnings'].append('远端目录在采样期间仍有写入,已按可逆归档处理')

    if mode == 'archive':
        dependents = _dependents(target['root'], target['stage_dir'], target['component'],
                                  target['run_id'])
        receipt['checks']['downstream_dependents'] = dependents
        if dependents:
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = '该 run 仍被其他 run 作为上游依赖,删除会断链'
            return receipt
        results = _result_files(folder)
        receipt['checks']['result_files'] = results
        if results and not force_results:
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = '该 run 已有有效计算结果,需确认后带 force_results=true 再删'
            return receipt

    inventory = _inventory(folder)
    entries = inventory.pop('entries')
    receipt['inventory'] = dict(inventory, entries=[[p, s] for p, s in entries[:INVENTORY_LIMIT]],
                                 truncated=len(entries) > INVENTORY_LIMIT)
    token = _token(folder, target['remote'], entries)
    receipt['token'] = token
    if dry_run:
        receipt['status'] = 'planned'
        receipt['next_step'] = '确认清单后带 token 执行清除' if mode == 'purge' else '确认清单后执行归档'
        return receipt

    if mode == 'purge':
        if not confirm:
            raise ValueError('清除不可逆,必须带 confirm=清单 token')
        if str(confirm) != token:
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = 'confirm 与当前清单不符,内容可能已变化,已拒绝清除'
            return receipt
        newest = (remote_check.get('inventory') or {}).get('newest_mtime') or 0.0
        if newest and datetime.now(timezone.utc).timestamp() - newest < PURGE_RECENT_WRITE_SECONDS:
            receipt['status'] = 'blocked'
            receipt['blocked_reason'] = '远端归档目录最近仍有写入,拒绝清除'
            return receipt

    # 远端先动:远端才是真正在跑、有数据的那一份;远端失败就整体停下,本地保持原样。
    if mode == 'archive':
        remote_archive = str(Path(target['remote_root']) / ARCHIVE_DIR / target['archive_id'])
    else:
        remote_archive = target['remote']
    action = _remote_call(_remote_script(REMOTE_ACTION, run_path=target['remote'],
                                         archive_path=remote_archive, mode=mode),
                          marker='__CLEANUP_ACTION__')
    receipt['checks']['remote_action'] = action
    remote_missing = action.get('action') == 'missing'
    if remote_missing:
        # 远端从来没有这个目录(准备过但没提交)或已被别人删掉:远端无事可做,继续本地处理。
        receipt['warnings'].append('远端目录不存在,已按仅本地处理')
    elif action.get('action') != ('archived' if mode == 'archive' else 'purged'):
        receipt['status'] = 'blocked'
        receipt['blocked_reason'] = action.get('reason', '远端未执行,本地未改动')
        return receipt

    if mode == 'archive':
        archive_dir = target['root'] / ARCHIVE_DIR / target['archive_id']
        archive_dir.parent.mkdir(parents=True, exist_ok=True)
        if archive_dir.exists():
            receipt['status'] = 'partial'
            receipt['blocked_reason'] = '远端已归档,本地归档目标已存在,本地未移动'
            receipt['record'] = _append_record(project_id, dict(
                at=run_module.now(), action='archive', status='partial',
                project=project_id, stage=target['stage_dir'], component=target['component'],
                run=target['run_id'], archive_id=target['archive_id'],
                local=str(folder), remote=target['remote'], remote_archive=remote_archive,
                inventory=receipt['inventory'], checks=receipt['checks'],
                warnings=receipt['warnings']))
            return receipt
        # 归档后这个 run 不允许再被恢复或重新提交。
        workflow.atomic_json(folder / '.run' / 'stop.json',
                             {'stopped_at': run_module.now(), 'reason': 'archived'})
        os.rename(folder, archive_dir)
        note = archive_dir / '.run' / 'logs' / 'deletion.json'
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(json.dumps(dict(at=run_module.now(), action='archive',
                                        project=project_id, stage=target['stage_dir'],
                                        component=target['component'], run=target['run_id'],
                                        archive_id=target['archive_id'],
                                        inventory=receipt['inventory'],
                                        checks=receipt['checks']), ensure_ascii=False, indent=2))
        receipt['archived_to'] = str(archive_dir)
    else:
        shutil.rmtree(folder)

    receipt['status'] = 'archived' if mode == 'archive' else 'purged'
    receipt['record'] = _append_record(project_id, dict(
        at=run_module.now(), action=mode, status=receipt['status'], project=project_id,
        stage=target['stage_dir'], component=target['component'], run=target['run_id'],
        archive_id=target['archive_id'], local=str(folder), remote=target['remote'],
        remote_archive=remote_archive, inventory=receipt['inventory'],
        checks=receipt['checks'], warnings=receipt['warnings'],
        force_results=bool(force_results)))
    return receipt
