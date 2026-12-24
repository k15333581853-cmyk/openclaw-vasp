"""Cancel one band run, then independently offer remote/local cleanup."""
import shutil
from core import project, run
from stages.band import _result


def ask_delete(label, path):
    try:
        return input(f'是否删除该 run 的{label}目录 {path}? [y/n] (默认 n): ').strip().lower() in ('y', 'yes')
    except (EOFError, KeyboardInterrupt):
        return False


def cancel(project_id, run_id):
    if project.sanitize_project_id(project_id) != project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('项目名或 band run 无效')
    data = project.load(project_id)
    root = project.local_project_root(project_id)
    folder = run.run_path(root, 'band', run_id)
    # Never follow a symlink into another run/project during cleanup.
    if folder.is_symlink() or folder.resolve() != root.resolve()/'06_band'/run_id:
        raise ValueError('本地 run 路径不安全')
    manifest = run.read_manifest(folder)
    remote = run.remote_run_path(data['remote_root'], 'band', run_id)
    recorded = manifest.get('remote_directory') or manifest.get('remote_planned')
    if recorded != remote:
        raise ValueError('远端目录与所选项目/band/run 不一致')
    print(f'取消/清理 06_band · {project_id} · {run_id}\n本地: {folder}\n远端: {remote}\nPBS: {manifest.get("pbs_name")} · {manifest.get("job_id")}')
    from server_sync import JumpSession, load_config
    session = JumpSession(load_config())
    session.open()
    try:
        script = f'''
import pathlib,subprocess,re,time,json
remote={remote!r};name={manifest.get('pbs_name')!r};stored={str(manifest.get('job_id') or '')!r}
def jobs():
 p=subprocess.run(['qstat','-f'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=20)
 if p.returncode: raise RuntimeError('无法确认 PBS 队列: '+p.stderr)
 result=[]
 for block in re.split(r'(?m)^Job Id:\\s*',p.stdout)[1:]:
  jid=block.splitlines()[0].strip()
  joined=re.sub(r'\\n\\t','',block)
  n=re.search(r'(?m)^\\s*Job_Name\\s*=\\s*(.*)$',joined)
  work=re.search(r'PBS_O_WORKDIR=([^,\\s]+)',joined)
  match=(work and work.group(1)==remote) or (n and name and n.group(1).strip()==name)
  if stored and jid.split('.')[0]==stored.split('.')[0] and not match:
   raise RuntimeError('记录的 PBS 编号属于其他任务，停止操作')
  if match: result.append(jid)
 return result
ids=jobs()
if len(ids)>1: raise RuntimeError('多个 PBS 任务匹配该 run，停止操作')
for jid in ids:
 p=subprocess.run(['qdel',jid],stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=20)
 if p.returncode and jobs(): raise RuntimeError('qdel 失败: '+p.stderr)
for i in range(20):
 if not jobs(): break
 time.sleep(2)
else: raise RuntimeError('任务仍在队列中，停止删除；请稍后重试')
print('__BAND_CANCEL__'+json.dumps({{'cancelled_job_ids':ids}}))
'''
        result = _result(session, script, '__BAND_CANCEL__', timeout=100)
        manifest['job_id'] = None
        manifest['status'] = 'cancelled' if result['cancelled_job_ids'] else manifest.get('status', 'unknown')
        manifest['cancellation'] = dict(result, checked_at=run.now())
        run.write_manifest(folder, manifest)
        print('任务已退出队列。' if result['cancelled_job_ids'] else '队列中没有该 run 的任务，可清理文件。')
        if ask_delete('远端', remote):
            cleanup = f'''
import pathlib,shutil,json
p=pathlib.Path({remote!r})
if p.is_symlink() or p.resolve()!=p: raise RuntimeError('远端目录含符号链接，拒绝删除')
if p.exists(): shutil.rmtree(str(p))
print('__BAND_REMOVED__'+json.dumps(True))
'''
            # Recheck queue immediately before cleanup, including after user's prompt.
            _result(session, script, '__BAND_CANCEL__', timeout=100)
            _result(session, cleanup, '__BAND_REMOVED__')
            manifest['remote_directory'] = None
            manifest['remote_planned'] = None
            manifest['remote_deleted_at'] = run.now()
            run.write_manifest(folder, manifest)
            print('已删除远端 run 目录。')
        else:
            print('已保留远端目录。')
        if ask_delete('本地', folder):
            _result(session, script, '__BAND_CANCEL__', timeout=100)
            if folder.is_symlink() or folder.resolve() != root.resolve()/'06_band'/run_id:
                raise ValueError('本地 run 路径发生变化，拒绝删除')
            shutil.rmtree(folder)
            print('已删除本地 run 目录。')
        else:
            print('已保留本地目录。')
        return True
    finally:
        session.close()
