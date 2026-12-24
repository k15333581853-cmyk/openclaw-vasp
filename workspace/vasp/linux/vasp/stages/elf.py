"""Reuse the complete-system ELFCAR from 04_chgdiff; no new VASP job."""
import os
import shutil
from pathlib import Path
from core import project, run
from stages.band import _result, next_band_run
from remote.elf_inventory import scan


def source_runs(project_id):
    root = project.local_project_root(project_id)/'04_chgdiff'/'combined'
    return sorted((p.name for p in root.glob('run-*') if run.RUN_RE.fullmatch(p.name)), key=lambda n:int(n[4:]))


def prepare(project_id, source_run=None, run_id=None):
    if project.sanitize_project_id(project_id)!=project_id or (source_run is not None and not run.RUN_RE.fullmatch(source_run)):
        raise ValueError('项目名或来源 run 无效')
    if run_id is not None and not run.RUN_RE.fullmatch(run_id):
        raise ValueError('新 run 编号无效')
    data=project.load(project_id);root=project.local_project_root(project_id)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open();folder=None
    try:
        inventory=scan(session,data['remote_root'])
        if source_run is None:
            if not inventory['completed_source_runs']:
                raise ValueError('远端没有已收敛且包含 ELFCAR 的完整体系差分 run')
            source_run=inventory['completed_source_runs'][-1]
        source=project.remote_run_path(data,'combined',source_run)
        local_base=run.stage_path(root,'elf')
        local_ids=[p.name for p in local_base.glob('run-*') if run.RUN_RE.fullmatch(p.name)]
        occupied=set(local_ids)|set(inventory['elf_runs'])
        if run_id is not None and run_id in occupied:
            raise ValueError('ELF run 已存在，不能覆盖：'+run_id)
        run_id=run_id or next_band_run(local_ids,inventory['elf_runs'])
        print(f'自动来源：04_chgdiff/combined/{source_run}；目标：07_elf/{run_id}')
        check=f'''
import pathlib,hashlib,json
p=pathlib.Path({source!r})
f=p/'ELFCAR'
if not f.is_file() or not f.stat().st_size: raise RuntimeError('04_chgdiff 完整体系没有 ELFCAR，请先完成 LELF=T 的计算')
if not (p/'OUTCAR').is_file() or 'General timing and accounting' not in (p/'OUTCAR').read_text(errors='replace')[-30000:]: raise RuntimeError('源计算尚未正常结束')
if 'aborting loop because EDIFF is reached' not in (p/'OUTCAR').read_text(errors='replace'): raise RuntimeError('源计算尚未电子收敛')
h=hashlib.sha256()
with f.open('rb') as stream:
 for block in iter(lambda:stream.read(1048576),b''): h.update(block)
print('__ELF_SOURCE__'+json.dumps({{'size':f.stat().st_size,'sha256':h.hexdigest()}}))
'''
        info=_result(session,check,'__ELF_SOURCE__',timeout=120)
        run_id,folder=run.create_run(root,'elf',run_id)
        remote=run.remote_run_path(data['remote_root'],'elf',run_id)
        manifest=dict(schema_version=2,project_id=project_id,stage='07_elf',run_id=run_id,status='preparing',job_id=None,
            dependencies=[f'04_chgdiff/combined/{source_run}'],source_chgdiff_run=source_run,source_remote=source,
            remote_planned=remote,remote_directory=None,elfcar=info,timestamps={'created_at':run.now()})
        run.write_manifest(folder,manifest)
        script=f'''
import pathlib,shutil,json
src=pathlib.Path({source!r})/'ELFCAR';dst=pathlib.Path({remote!r})
dst.mkdir(parents=True,exist_ok=False)
shutil.copy2(str(src),str(dst/'ELFCAR'))
print('__ELF_READY__'+json.dumps(True))
'''
        _result(session,script,'__ELF_READY__',timeout=120)
        target=run.input_dir(folder)/'ELFCAR'
        cached=root/'04_chgdiff'/'combined'/source_run/'output'/'ELFCAR'
        if cached.is_file() and cached.stat().st_size==info['size'] and run.sha256(cached)==info['sha256']:
            try:os.link(cached,target)
            except OSError:shutil.copy2(cached,target)
        else:session.download(remote+'/ELFCAR',target)
        if target.stat().st_size!=info['size'] or run.sha256(target)!=info['sha256']:
            raise ValueError('ELFCAR 下载校验失败')
        manifest.update(status='prepared',remote_directory=remote,input_files={'ELFCAR':{'path':'input/ELFCAR','sha256':info['sha256']}})
        manifest['timestamps']['prepared_at']=run.now();run.write_manifest(folder,manifest)
        print(f'已准备 {folder}；仅复用 ELFCAR，不提交 VASP。')
        return manifest
    except BaseException as exc:
        if folder is not None:run.update_manifest(folder,status='prepare_failed',error=f'{type(exc).__name__}: {exc}')
        raise
    finally:session.close()
