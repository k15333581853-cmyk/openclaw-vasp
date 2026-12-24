"""Prepare either COHP component, including all step-two inputs up front."""
import re
from core import project,run,cohp
from core.incar import set_parameters
from remote.python_exec import run_python
from remote.cohp_inventory import resolve

KPOINTS_STDIN='1\n102\n2\n0.03\n0\n0\n'
INCAR_STDIN='1\n101\nST\n0\n0\n'


def patch_incar(path):
    set_parameters(path,{'NSW':'0','ISIF':'0','ISYM':'-1'})


def validate_kpoints(path):
    lines=[x.strip() for x in path.read_text().splitlines() if x.strip()]
    if len(lines)<5 or int(lines[1])!=0 or not lines[2].lower().startswith('g'):
        raise ValueError('102 未生成有效的 Gamma 网格 KPOINTS')
    grid=[int(v) for v in lines[3].split()]
    if len(grid)!=3 or min(grid)<1:raise ValueError('KPOINTS 网格无效')
    return grid


def prepare(project_id,opt_run=None,run_id=None,allow_unconverged_opt=False):
    if project.sanitize_project_id(project_id)!=project_id or (opt_run is not None and not run.RUN_RE.fullmatch(opt_run)):raise ValueError('项目名或 opt run 无效')
    if run_id is not None and not run.RUN_RE.fullmatch(run_id):raise ValueError('新 run 编号无效')
    data=project.load(project_id);root=project.local_project_root(project_id)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open();folder=None
    try:
        opt_run,run_id=resolve(session,data['remote_root'],root,'singlepoint',opt_run,run_id,allow_unconverged_opt)
        source=run.remote_run_path(data['remote_root'],'opt',opt_run)
        local_source=run.run_path(root,'opt',opt_run)
        if run.manifest_path(local_source).is_file():
            m=run.read_manifest(local_source);recorded=m.get('remote_directory') or m.get('remote_planned')
            if recorded and recorded!=source:raise ValueError('优化记录与指定远端目录不一致')
        check=f'''
from pathlib import Path
import hashlib,json
p=Path({source!r})
for n in ['CONTCAR','POTCAR','OUTCAR','runvasp.pbs']:
 if not (p/n).is_file() or not (p/n).stat().st_size: raise RuntimeError('优化结果缺少 '+n)
t=(p/'OUTCAR').read_text(errors='replace')
if 'General timing and accounting' not in t[-30000:]: raise RuntimeError('优化尚未正常结束，不能用作 COHP 来源')
if 'reached required accuracy' not in t and not {allow_unconverged_opt!r}: raise RuntimeError('优化未达到力收敛阈值，不能默认用作 COHP 来源')
print('__COHP_SOURCE__'+json.dumps({{n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in ['CONTCAR','POTCAR']}}))
'''
        source_hashes=run_python(session,check,'__COHP_SOURCE__')
        run_id,folder=cohp.create_run(root,'singlepoint',run_id)
        remote=cohp.remote_path(data['remote_root'],'singlepoint',run_id)
        manifest=dict(schema_version=2,project_id=project_id,stage='08_cohp',component='01_singlepoint',run_id=run_id,
            status='preparing',job_id=None,dependencies=[f'01_opt/{opt_run}'],source_opt_run=opt_run,source_opt_remote=source,
            remote_directory=None,remote_planned=remote,source_hashes=source_hashes,allow_unconverged_opt=allow_unconverged_opt,
            vaspkit={'kpoints':KPOINTS_STDIN.splitlines(),'incar':INCAR_STDIN.splitlines()},timestamps={'created_at':run.now()})
        run.write_manifest(folder,manifest)
        script=f'''
from pathlib import Path
import tempfile,subprocess,shutil,json
src=Path({source!r});dst=Path({remote!r});dst.mkdir(parents=True,exist_ok=False)
logs=dst/'.run/logs'/'vaspkit';logs.mkdir(parents=True)
for old,new in [('CONTCAR','POSCAR'),('POTCAR','POTCAR'),('runvasp.pbs','runvasp.pbs')]: shutil.copy2(str(src/old),str(dst/new))
for label,stdin,wanted in [('102-kpoints',{KPOINTS_STDIN!r},'KPOINTS'),('101-st',{INCAR_STDIN!r},'INCAR')]:
 with tempfile.TemporaryDirectory(prefix='cohp-'+label+'-') as tmp:
  work=Path(tmp);shutil.copy2(str(dst/'POSCAR'),str(work/'POSCAR'))
  with (logs/(label+'.log')).open('w') as log:
   result=subprocess.run(['vaspkit'],input=stdin,cwd=str(work),stdout=log,stderr=subprocess.STDOUT,universal_newlines=True,timeout=120)
  if not (work/wanted).is_file() or not (work/wanted).stat().st_size: raise RuntimeError('VASPKIT 未生成 '+wanted+'，见 '+str(logs/(label+'.log')))
  shutil.copy2(str(work/wanted),str(dst/wanted))
print('__COHP_PREPARED__'+json.dumps(True))
'''
        run_python(session,script,'__COHP_PREPARED__',timeout=280)
        inputs=run.input_dir(folder);logs=run.log_dir(folder)/'vaspkit';logs.mkdir()
        for name in ['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs']:session.download(remote+'/'+name,inputs/name)
        for name in ['102-kpoints.log','101-st.log']:session.download(remote+'/.run/logs/vaspkit/'+name,logs/name)
        for name,source_name in [('POSCAR','CONTCAR'),('POTCAR','POTCAR')]:
            if run.sha256(inputs/name)!=source_hashes[source_name]:raise ValueError(name+' 与优化来源不一致')
        grid=validate_kpoints(inputs/'KPOINTS');patch_incar(inputs/'INCAR')
        pbs_name=f'{project_id}-cohp-sp-{run_id}';pbs=inputs/'runvasp.pbs'
        text=pbs.read_text();text,count=re.subn(r'(?m)^#PBS\s+-N\s+\S+','#PBS -N '+pbs_name,text,count=1)
        if not count:raise ValueError('源 PBS 脚本缺少任务名指令')
        pbs.write_text(text)
        files={n:(inputs/n).read_text() for n in ['INCAR','runvasp.pbs']}
        finish=f'''
from pathlib import Path
import json
p=Path({remote!r})
for name,text in {files!r}.items(): (p/name).write_text(text)
print('__COHP_UPDATED__'+json.dumps(True))
'''
        run_python(session,finish,'__COHP_UPDATED__')
        manifest.update(status='prepared',remote_directory=remote,pbs_name=pbs_name,kpoints_grid=grid,
            input_files={p.name:{'path':'input/'+p.name,'sha256':run.sha256(p)} for p in inputs.iterdir() if p.is_file()})
        manifest['timestamps']['prepared_at']=run.now();run.write_manifest(folder,manifest)
        print(f'已准备 {folder}\n远端: {remote}\n未提交计算。')
        return manifest
    except BaseException as exc:
        if folder is not None:run.update_manifest(folder,status='prepare_failed',error=f'{type(exc).__name__}: {exc}')
        raise
    finally:session.close()


def prepare_cohp(project_id,singlepoint_run=None,pairs=None,emin=-5,emax=5,run_id=None):
    """Prepare the second VASP singlepoint, independently of LOBSTER."""
    import io,json
    from pathlib import Path
    from ase.io.vasp import read_vasp_configuration
    if project.sanitize_project_id(project_id)!=project_id or (singlepoint_run is not None and not run.RUN_RE.fullmatch(singlepoint_run)):raise ValueError('项目或单点 run 无效')
    if run_id is not None and not run.RUN_RE.fullmatch(run_id):raise ValueError('新 run 无效')
    cohp.lobsterin_text([],emin,emax)  # Validate energy range before connecting.
    data=project.load(project_id);root=project.local_project_root(project_id)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open();folder=None
    try:
        singlepoint_run,run_id=resolve(session,data['remote_root'],root,'second',singlepoint_run,run_id)
        source=cohp.remote_path(data['remote_root'],'singlepoint',singlepoint_run)
        local_source=cohp.run_path(root,'singlepoint',singlepoint_run)
        if run.manifest_path(local_source).is_file():
            source_manifest=run.read_manifest(local_source)
            if source_manifest.get('remote_directory')!=source:raise ValueError('来源单点 run 的远端目录不一致')
        check=rf'''
from pathlib import Path
import hashlib,re,json
p=Path({source!r})
for n in ['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs','OUTCAR']:
 if not (p/n).is_file() or not (p/n).stat().st_size: raise RuntimeError('单点计算缺少 '+n)
t=(p/'OUTCAR').read_text(errors='replace')
if 'General timing and accounting' not in t[-30000:] or 'aborting loop because EDIFF is reached' not in t: raise RuntimeError('源单点计算尚未正常收敛结束')
lines=[line for line in t.splitlines() if re.search(r'\bNBANDS\s*=',line)]
print('__COHP_NBANDS__'+json.dumps({{'nbands_lines':lines,'poscar':(p/'POSCAR').read_text(),'hashes':{{n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in ['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs']}}}}))
'''
        info=run_python(session,check,'__COHP_NBANDS__')
        original_nbands=cohp.parse_nbands('\n'.join(info['nbands_lines']))
        atoms=read_vasp_configuration(io.StringIO(info['poscar']));selected=cohp.validate_pairs(pairs,len(atoms)) if pairs else []
        lobsterin=cohp.lobsterin_text(selected,emin,emax)
        run_id,folder=cohp.create_run(root,'second',run_id);remote=cohp.remote_path(data['remote_root'],'second',run_id)
        manifest=dict(schema_version=2,project_id=project_id,stage='08_cohp',component='02_singlepoint',run_id=run_id,
            status='preparing',job_id=None,vasp_job_id=None,lobster_job_id=None,
            dependencies=[f'08_cohp/01_singlepoint/{singlepoint_run}'],source_singlepoint_run=singlepoint_run,
            source_singlepoint_remote=source,remote_directory=None,remote_planned=remote,
            source_nbands=original_nbands,requested_nbands=2*original_nbands,
            atom_pairs=selected,energy_range=[emin,emax],natoms=len(atoms),timestamps={'created_at':run.now()})
        run.write_manifest(folder,manifest)
        copy=f'''
from pathlib import Path
import shutil,json
src=Path({source!r});dst=Path({remote!r});dst.mkdir(parents=True,exist_ok=False)
for name in ['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs']: shutil.copy2(str(src/name),str(dst/name))
(dst/'.run/logs').mkdir(parents=True)
print('__COHP_COPIED__'+json.dumps(True))
'''
        run_python(session,copy,'__COHP_COPIED__')
        inputs=run.input_dir(folder)
        for name in ['POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs']:
            session.download(remote+'/'+name,inputs/name)
            if run.sha256(inputs/name)!=info['hashes'][name]:raise ValueError(name+' 来源校验失败')
        set_parameters(inputs/'INCAR',{'NBANDS':str(2*original_nbands),'LCHARG':'.TRUE.','LWAVE':'.TRUE.'})
        pbs_name=f'{project_id}-cohp-vasp-{run_id}';pbs=inputs/'runvasp.pbs'
        pbs.write_text(re.sub(r'(?m)^#PBS\s+-N\s+\S+','#PBS -N '+pbs_name,pbs.read_text(),count=1))
        files={n:(inputs/n).read_text() for n in ['INCAR','runvasp.pbs']}
        finish=f'''
from pathlib import Path
import json
p=Path({remote!r})
for name,text in {files!r}.items(): (p/name).write_text(text)
print('__COHP_UPDATED__'+json.dumps(True))
'''
        run_python(session,finish,'__COHP_UPDATED__')
        (run.log_dir(folder)/'source-nbands.json').write_text(json.dumps({'source':source+'/OUTCAR','lines':info['nbands_lines'],
            'actual_nbands':original_nbands,'requested_nbands':2*original_nbands},ensure_ascii=False,indent=2)+'\n')
        manifest.update(status='prepared',remote_directory=remote,pbs_name=pbs_name,
            input_files={p.name:{'path':'input/'+p.name,'sha256':run.sha256(p)} for p in inputs.iterdir() if p.is_file()})
        manifest['timestamps']['prepared_at']=run.now();run.write_manifest(folder,manifest)
        print(f'已准备 {folder}\nNBANDS: {original_nbands} → {2*original_nbands}\n第二次单点输入已准备好；完成后再准备 03_cohp。')
        return manifest
    except BaseException as exc:
        if folder is not None:run.update_manifest(folder,status='prepare_failed',error=f'{type(exc).__name__}: {exc}')
        raise
    finally:session.close()


def prepare_lobster(project_id,second_run=None,pairs=None,emin=-5,emax=5,run_id=None):
    """Prepare a separate LOBSTER run referencing a completed second singlepoint."""
    import io,json
    from pathlib import Path
    from ase.io.vasp import read_vasp_configuration
    if project.sanitize_project_id(project_id)!=project_id:raise ValueError('项目名无效')
    data=project.load(project_id);root=project.local_project_root(project_id)
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open();folder=None
    try:
        second_run,run_id=resolve(session,data['remote_root'],root,'cohp',second_run,run_id)
        source=cohp.remote_path(data['remote_root'],'second',second_run)
        parent=run.read_manifest(cohp.run_path(root,'second',second_run))
        if parent.get('remote_directory')!=source:raise ValueError('第二次单点来源不一致')
        script=f'''
from pathlib import Path
import json
p=Path({source!r})
t=(p/'OUTCAR').read_text(errors='replace')
if 'General timing and accounting' not in t[-30000:] or 'aborting loop because EDIFF is reached' not in t:raise RuntimeError('第二次单点尚未正常收敛结束')
for n in ['WAVECAR','CHGCAR','POSCAR','CONTCAR','POTCAR','INCAR','KPOINTS','OUTCAR','vasprun.xml']:
 if not (p/n).is_file() or not (p/n).stat().st_size:raise RuntimeError('缺少 '+n)
print('__LOBSTER_SOURCE__'+json.dumps({{'outcar':'\\n'.join(line for line in t.splitlines() if 'NBANDS' in line),'poscar':(p/'POSCAR').read_text()}}))
'''
        info=run_python(session,script,'__LOBSTER_SOURCE__')
        nbands=cohp.parse_nbands(info['outcar'])
        if nbands!=parent['requested_nbands']:raise ValueError('实际 NBANDS 与第二次单点目标不一致')
        atoms=read_vasp_configuration(io.StringIO(info['poscar']));selected=cohp.validate_pairs(pairs,len(atoms))
        text=cohp.lobsterin_text(selected,emin,emax)
        run_id,folder=cohp.create_run(root,'cohp',run_id);remote=cohp.remote_path(data['remote_root'],'cohp',run_id)
        m=dict(schema_version=2,project_id=project_id,stage='08_cohp',component='03_cohp',run_id=run_id,
            status='preparing',job_id=None,lobster_job_id=None,remote_directory=remote,
            source_second_remote=source,source_second_run=second_run,requested_nbands=nbands,
            dependencies=[f'08_cohp/02_singlepoint/{second_run}'],atom_pairs=selected,energy_range=[emin,emax],
            timestamps={'created_at':run.now()})
        run.write_manifest(folder,m)
        template=Path(__file__).resolve().parents[1]/'templates/cohp/lobster.pbs'
        pbs=template.read_text()
        for flag,value in [('N',f'{project_id}-cohp-{run_id}'),('e','.run/logs/lobster/batch.err'),('o','.run/logs/lobster/batch.out')]:
            pbs=re.sub(r'(?m)^#PBS\s+-'+flag+r'\s+\S+','#PBS -'+flag+' '+value,pbs,count=1)
        inputs=run.input_dir(folder);(inputs/'lobsterin').write_text(text);(inputs/'lobster.pbs').write_text(pbs)
        files={'lobsterin':text,'lobster.pbs':pbs}
        script=f'''
from pathlib import Path
import json
p=Path({remote!r});p.mkdir(parents=True,exist_ok=False)
(p/'.run/logs'/'lobster').mkdir(parents=True)
for n in ['WAVECAR','CHGCAR','POSCAR','CONTCAR','POTCAR','INCAR','KPOINTS','OUTCAR','vasprun.xml']:(p/n).symlink_to(Path({source!r})/n)
for n,t in {files!r}.items():(p/n).write_text(t)
print('__LOBSTER_READY__'+json.dumps(True))
'''
        run_python(session,script,'__LOBSTER_READY__')
        (run.log_dir(folder)/'source-files.json').write_text(json.dumps({'source':source,'remote_links':['WAVECAR','CHGCAR','POSCAR','CONTCAR','POTCAR','INCAR','KPOINTS','OUTCAR','vasprun.xml']},indent=2)+'\n')
        m.update(status='prepared',input_files={p.name:{'sha256':run.sha256(p),'path':'input/'+p.name} for p in inputs.iterdir()})
        run.write_manifest(folder,m);print('已准备 '+str(folder)+'，未提交 LOBSTER。');return m
    except BaseException as exc:
        if folder is not None:run.update_manifest(folder,status='prepare_failed',error=str(exc))
        raise
    finally:session.close()
