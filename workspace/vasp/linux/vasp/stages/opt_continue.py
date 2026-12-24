"""Prepare a new OPT run from a finished, unconverged run without retuning it."""
import re
import shutil
from pathlib import Path

from core import project, run, workflow
from remote import workflow_jobs as jobs


def validate_source(remote):
    snapshot = jobs.inspect(remote, 'opt')
    if snapshot['active'] or not snapshot['normal_end'] or snapshot['fatal']:
        raise ValueError('续算来源必须已退出队列、正常结束且没有致命错误')
    if snapshot['converged']:
        raise ValueError('来源已达到优化精度，无需续算')
    return snapshot


def prepare(project_id, source_run, run_id):
    if not run.RUN_RE.fullmatch(source_run):
        raise ValueError('无效的源 run')
    root = project.local_project_root(project_id)
    source = run.run_path(root, 'opt', source_run)
    data = project.load(project_id)
    remote = run.remote_run_path(data['remote_root'], 'opt', source_run)
    with workflow.lock(source):
        if workflow.busy(source) or (workflow.path(source).is_file() and workflow.alive(workflow.read(source))):
            raise ValueError('源流程仍在运行，请先等待或停止流程')
        validate_source(remote)
        required = ['POSCAR', 'INCAR', 'KPOINTS', 'POTCAR', 'runvasp.pbs']
        optional = ['vdw_kernel.bindat'] if (source/'input/vdw_kernel.bindat').is_file() else []
        names = required + optional
        for name in names:
            path = source/'input'/name
            if not path.is_file() or not path.stat().st_size:
                raise ValueError('源输入缺失：'+name)
        # Verify against files actually used on the server, not a subsequently edited INCAR.
        script = f'''
from pathlib import Path
import hashlib,json
p=Path({remote!r})
names={names + ['CONTCAR', 'OUTCAR']!r}
print('__WORKFLOW__'+json.dumps({{n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in names}}))
'''
        actual = jobs.remote_call(script)
        for name in names:
            if run.sha256(source/'input'/name) != actual[name]:
                raise ValueError('本地输入与历史实际运行不一致，拒绝自动续算：'+name)
        jobs.collect(source, remote, ['CONTCAR', 'OUTCAR'])
        for name in ('CONTCAR', 'OUTCAR'):
            if run.sha256(source/'output'/name) != actual[name]:
                raise ValueError('本地结果与远端不一致，拒绝续算：'+name)
        from ase.io import read
        import numpy as np
        atoms = read(source/'output/CONTCAR', format='vasp')
        original = read(source/'input/POSCAR', format='vasp')
        if (not len(atoms) or atoms.get_chemical_symbols() != original.get_chemical_symbols()
                or not np.isfinite(atoms.positions).all() or not np.isfinite(atoms.cell.array).all()
                or abs(atoms.cell.volume) < 1e-10):
            raise ValueError('CONTCAR 结构无效或原子顺序不匹配')
        text = (source/'output/OUTCAR').read_text(errors='replace')
        if 'General timing and accounting' not in text[-30000:]:
            raise ValueError('归档 OUTCAR 缺少正常结束标记')
        _, target = run.create_run(root, 'opt', run_id)
        for name in names:
            shutil.copy2(source/'input'/name, target/'input'/name)
        shutil.copy2(source/'output/CONTCAR', target/'input/POSCAR')
        pbs = target/'input/runvasp.pbs'
        pbs_text = pbs.read_text()
        pbs_text = re.sub(r'(?m)^#PBS\s+-N\s+.*$', f'#PBS -N {project_id}-opt-{run_id}', pbs_text)
        pbs_text = re.sub(r'(?m)^#PBS\s+-([oe])\s+.*$', r'#PBS -\1 .run/logs/batch.\1', pbs_text)
        pbs.write_text(pbs_text)
        inputs = {p.name: {'path': 'input/'+p.name, 'sha256': run.sha256(p)}
                  for p in (target/'input').iterdir() if p.is_file()}
        manifest = dict(schema_version=2, project_id=project_id, stage='01_opt', run_id=run_id,
                        status='prepared', job_id=None, remote_directory=None,
                        remote_planned=run.remote_run_path(data['remote_root'], 'opt', run_id),
                        dependencies=['01_opt/'+source_run], source_opt_run=source_run,
                        continuation={'source_remote': remote, 'source_hashes': actual,
                                      'parameter_changes': {}, 'mode': 'structure_only'},
                        input_files=inputs, timestamps={'prepared_at': run.now()})
        run.write_manifest(target, manifest)
        print(f'续算来源：01_opt/{source_run}/CONTCAR → {run_id}/POSCAR；INCAR/KPOINTS/POTCAR 原样继承')
        return manifest
