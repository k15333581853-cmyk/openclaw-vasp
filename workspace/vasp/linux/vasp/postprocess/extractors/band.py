"""Extract basic bands with VASPKIT 21 -> 211; preserve native filenames."""
import json
from core import project, run
from stages.band import _result


def extract(project_id, run_id, auto_plot=True):
    if project.sanitize_project_id(project_id) != project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('项目名或 band run 无效')
    data = project.load(project_id)
    folder = run.run_path(project.local_project_root(project_id), 'band', run_id)
    manifest = run.read_manifest(folder)
    remote = run.remote_run_path(data['remote_root'], 'band', run_id)
    if manifest.get('remote_directory') != remote:
        raise ValueError('band 记录的远端目录与项目/run 不一致')
    from server_sync import JumpSession, load_config
    session = JumpSession(load_config())
    session.open()
    try:
        script = f'''
import pathlib,shutil,subprocess,json
src=pathlib.Path({remote!r})
for name in ['INCAR','POSCAR','KPOINTS','EIGENVAL','DOSCAR','OUTCAR']:
 if not (src/name).is_file() or not (src/name).stat().st_size: raise RuntimeError('能带计算缺少 '+name)
if 'General timing and accounting' not in (src/'OUTCAR').read_text(errors='replace')[-30000:]: raise RuntimeError('能带计算尚未正常结束')
base=src/'postprocess';base.mkdir(exist_ok=True)
name='211-band';i=2
while (base/name).exists():
 name='211-band-'+str(i);i+=1
dst=base/name;dst.mkdir()
for name in ['INCAR','POSCAR','KPOINTS','EIGENVAL','DOSCAR']:
 (dst/name).symlink_to(src/name)
try:
 with (dst/'vaspkit.log').open('w') as log:
  subprocess.run(['vaspkit'],input='21\\n211\\n0\\n0\\n',universal_newlines=True,cwd=str(dst),stdout=log,stderr=subprocess.STDOUT,timeout=180)
finally:
 for name in ['INCAR','POSCAR','KPOINTS','EIGENVAL','DOSCAR']:
  if (dst/name).is_symlink(): (dst/name).unlink()
files=[p.name for p in dst.iterdir() if p.is_file() and (p.suffix.lower() in ['.dat','.png','.pdf','.svg'] or p.name in ['KLABELS','BAND_GAP']) and p.stat().st_size]
if not any('REFORMATTED' in n.upper() and 'BAND' in n.upper() for n in files): raise RuntimeError('211 未生成重排能带数据，请检查 '+str(dst/'vaspkit.log'))
logs=src/'.run/logs'/'vaspkit'/dst.name;logs.mkdir(parents=True,exist_ok=True)
(dst/'vaspkit.log').rename(logs/'vaspkit.log')
print('__BAND_EXPORT__'+json.dumps({{'remote_directory':str(dst),'name':dst.name,'files':sorted(files)}}))
'''
        result = _result(session, script, '__BAND_EXPORT__', timeout=240)
        out = run.output_dir(folder)/'vaspkit'/result['name']
        logs = run.log_dir(folder)/'vaspkit'/result['name']
        out.mkdir(parents=True, exist_ok=False)
        logs.mkdir(parents=True, exist_ok=False)
        for name in result['files']:
            session.download(result['remote_directory']+'/'+name, out/name)
        session.download(remote+'/.run/logs/vaspkit/'+result['name']+'/vaspkit.log', logs/'vaspkit.log')
        result.update(task='21 -> 211', exported_at=run.now(), source_run=run_id)
        (logs/'export.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        manifest.setdefault('band_exports', []).append(result)
        run.write_manifest(folder, manifest)
        print(f'能带结果已下载：{out}')
        if auto_plot:
            from postprocess.service import plot_run
            result['plot_result'] = plot_run(folder, 'band', result['name'])
        return result
    finally:
        session.close()
