"""Submit an explicitly selected, prepared band run exactly once."""
from core import project, run
from stages.band import _result


def submit(project_id, run_id):
    if project.sanitize_project_id(project_id) != project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('项目名或 band run 无效')
    data=project.load(project_id)
    folder=run.run_path(project.local_project_root(project_id),'band',run_id)
    manifest=run.read_manifest(folder)
    remote=run.remote_run_path(data['remote_root'],'band',run_id)
    if manifest.get('remote_directory')!=remote or manifest.get('status') not in ('prepared','submitting','submitted','running'):
        raise ValueError('只允许提交尚未提交的 prepared run；不重复提交或覆盖旧结果')
    from remote.workflow_jobs import submit as submit_job
    return submit_job(folder,remote)
