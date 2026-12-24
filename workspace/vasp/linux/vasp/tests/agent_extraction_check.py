"""Explicit live extraction acceptance on disposable remote/local workspaces.

Run with --execute to allow VASPKIT (never VASP/LOBSTER/PBS submission).
Only source Pd/05_dos/run-001 and Pd/06_band/run-001 are read. Temporary
remote symlinks avoid copying large files; only this script's token-marked
/tmp directory is removed. Existing results are never changed/deleted.
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp'),str(Path(__file__).parent)]
from core import project,run
from core.agent.config import load
from core.agent.mcp_client import MCPTools
from core.agent.runtime import Agent
from remote.workflow_jobs import remote_call
from test_agent import Scripted,call


async def check(workspace,config,remote_root,local_sources):
    base=workspace/'Pd';base.mkdir(parents=True)
    metadata=project.load('Pd');metadata['remote_root']=remote_root
    (base/'project.json').write_text(json.dumps(metadata))
    for stage,src in local_sources.items():
        folder=base/run.STAGE_DIRS[stage]/'run-001';(folder/'output').mkdir(parents=True)
        shutil.copytree(src/'input',folder/'input')
        m=run.read_manifest(src);m.pop('job_id',None);m['status']='completed'
        m['remote_directory']=remote_root+'/'+run.STAGE_DIRS[stage]+'/run-001'
        m.pop('remote_planned',None)
        run.write_manifest(folder,m)
    async with MCPTools(config,workspace) as tools:
        for stage in ('dos','band'):
            scope=dict(project_id='Pd',stage=stage,run_id='run-001')
            args=dict(project_id='Pd',run_id='run-001')
            if stage=='dos':args['requests']=[dict(task='115',selections=[dict(atoms='PD',orbitals='D'),dict(atoms='c',orbitals='P')])]
            model=Scripted([call('vasp_query_run',scope),call('vasp_extract_'+stage,args),dict(role='assistant',content='已核对本次提取结果。')])
            agent=Agent(model,tools,config,scope,True,True,journal_root=workspace.parent/'state')
            r=await agent.ask('为 Pd run-001 新增'+stage+'提取')
            assert r['status']=='answered' and not r['warnings'],r
            action=r['tool_calls'][-1]['result'];assert action['status']=='completed',action
            assert any('/output/vaspkit/' in p for p in r['files']),r
            if stage=='dos':assert any(p.endswith('.png') for p in r['files']),r
            else:
                name=action['data']['name']
                query=dict(project_id='Pd',stage='band',run_id='run-001')
                plot=dict(project_id='Pd',run_id='run-001',export_id=name)
                agent.model=Scripted([call('vasp_query_run',query),call('vasp_analysis_plot_band',plot),dict(role='assistant',content='已核对 Band 图。')])
                p=await agent.ask('再把 Pd run-001 刚提取的 Band 重绘')
                assert p['status']=='answered' and not p['warnings'],p
            print(stage,'Agent → real remote completion check → VASPKIT → download → PNG: PASS',flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    if not args.execute:raise SystemExit('Live extraction requires explicit --execute; does not submit calculations.')
    sources={s:project.local_project_root('Pd')/run.STAGE_DIRS[s]/'run-001' for s in ('dos','band')}
    remote_sources={s:run.read_manifest(p)['remote_directory'] for s,p in sources.items()}
    expected=project.load('Pd')['remote_root']
    for s,p in remote_sources.items():assert p==expected+'/'+run.STAGE_DIRS[s]+'/run-001',p
    token=uuid.uuid4().hex;remote='/tmp/school-tools-agent-check-'+token
    baseline={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for src in sources.values() for p in src.rglob('*') if p.is_file()}
    script=f'''
from pathlib import Path
import json
root=Path({remote!r});root.mkdir(exist_ok=False);(root/'.owner-token').write_text({token!r})
for stage,source in {remote_sources!r}.items():
 src=Path(source)
 if 'General timing and accounting' not in (src/'OUTCAR').read_text(errors='replace')[-30000:]:raise RuntimeError('source calculation not finished')
 folder=root/'Pd'/{{'dos':'05_dos','band':'06_band'}}[stage]/'run-001';folder.mkdir(parents=True)
 for name in ('INCAR','POSCAR','KPOINTS','POTCAR','DOSCAR','EIGENVAL','OUTCAR','PROCAR'):
  p=src/name
  if p.is_file(): (folder/name).symlink_to(p)
print('__AGENT_SCRATCH__'+json.dumps({{'root':str(root/'Pd')}}))
'''
    try:
        info=remote_call(script,marker='__AGENT_SCRATCH__',timeout=60)
        print('Disposable remote scratch created; originals linked read-only for extraction.',flush=True)
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(check(Path(tmp)/'workspaces',load(),info['root'],sources))
        for p,digest in baseline.items():assert hashlib.sha256(Path(p).read_bytes()).hexdigest()==digest,p
        print('Local formal DOS/Band sources unchanged: PASS',flush=True)
    finally:
        cleanup=f'''
from pathlib import Path
import shutil,json
p=Path({remote!r})
if p.exists():
 if p.parent!=Path('/tmp') or p.is_symlink() or (p/'.owner-token').read_text()!={token!r}:raise RuntimeError('scratch ownership check failed')
 shutil.rmtree(p)
print('__AGENT_CLEANUP__'+json.dumps({{'removed_own_scratch':True}}))
'''
        remote_call(cleanup,marker='__AGENT_CLEANUP__',timeout=60)
        print('Only this test’s token-marked remote scratch removed.',flush=True)
    print('ALL LIVE EXTRACTION CHECKS PASSED; no calculation submission',flush=True)


if __name__=='__main__':main()
