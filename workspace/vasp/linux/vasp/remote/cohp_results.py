"""Mirror generated COHP reports and their provenance in the selected run only."""
from core import project,run,cohp
from remote.python_exec import run_python


def sync_results(project_id,run_id,files=None):
    data=project.load(project_id)
    folder=cohp.run_path(project.local_project_root(project_id),'cohp',run_id)
    m=run.read_manifest(folder);remote=cohp.remote_path(data['remote_root'],'cohp',run_id)
    if m.get('remote_directory')!=remote:raise ValueError('结果 run 与远端目录不一致')
    from server_sync import JumpSession,load_config
    session=JumpSession(load_config());session.open()
    try:
        script=f'''
from pathlib import Path
import json
p=Path({remote!r})
if not p.is_dir():raise RuntimeError('选定远端 run 不存在')
for n in ['output','.run/logs']:(p/n).mkdir(parents=True,exist_ok=True)
print('__COHP_SYNC__'+json.dumps(True))
'''
        run_python(session,script,'__COHP_SYNC__')
        for relative in files or ['output/COHP.png','output/bond-strength.json','output/bond-strength.txt','.run/logs/plot.json','.run/run.json']:
            from pathlib import PurePosixPath
            p=PurePosixPath(relative)
            if p.is_absolute() or '..' in p.parts or p.parts[0] not in ('output','.run'):raise ValueError('同步路径超出当前 run')
            session.upload(folder/relative,remote+'/'+relative)
    finally:session.close()
