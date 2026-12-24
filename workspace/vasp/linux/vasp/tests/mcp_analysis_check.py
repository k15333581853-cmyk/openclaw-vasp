"""Real analysis stdio MCP on copies of Pd results; no network extraction/jobs.

Missing real sources fail explicitly. Every generated file stays in a temporary
workspace; original inputs, results and metadata are hash-checked afterwards.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

ROOT=Path(__file__).resolve().parents[3]
SOURCE=Path(os.environ.get('VASP_TEST_WORKSPACES_ROOT',str(ROOT/'workspaces')))/'Pd'
ORIGINALS={}


def copy(source,target):
    if not source.is_file():raise FileNotFoundError('Required real test source: '+str(source))
    ORIGINALS[source]=hashlib.sha256(source.read_bytes()).hexdigest()
    target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)


def fixture(root):
    base=root/'Pd';copy(SOURCE/'project.json',base/'project.json')
    relative=['03_bader','05_dos','06_band','07_elf','08_cohp/03_cohp','04_chgdiff/combined']
    for stage in relative:
        folder=base/stage/'run-001';src=SOURCE/stage/'run-001'
        copy(src/'.run/run.json',folder/'.run/run.json')
        (folder/'output').mkdir(exist_ok=True)
    folder=base/'03_bader/run-001';src=SOURCE/'03_bader/run-001'
    for name in ('input/POSCAR','output/ACF.dat','output/ZVAL.txt'):copy(src/name,folder/name)
    for stage,batches in [('05_dos',['111-total-DOS','114-selected-atoms-Pd-C','115-selected-orbitals-Pd-d-C-p']),('06_band',['211-band'])]:
        folder=base/stage/'run-001';src=SOURCE/stage/'run-001'
        copy(src/'input/POSCAR',folder/'input/POSCAR')
        for batch in batches:
            for p in (src/'output/vaspkit'/batch).iterdir():
                if p.is_file():copy(p,folder/'output/vaspkit'/batch/p.name)
            logs=src/'.run/logs/vaspkit'/batch
            if logs.is_dir():
                for p in logs.iterdir():
                    if p.is_file():copy(p,folder/'.run/logs/vaspkit'/batch/p.name)
    folder=base/'08_cohp/03_cohp/run-001';src=SOURCE/'08_cohp/03_cohp/run-001'
    for name in ('output/ICOHPLIST.lobster','output/COHPCAR.lobster','.run/logs/lobsterout'):copy(src/name,folder/name)
    copy(SOURCE/'07_elf/run-001/input/ELFCAR',base/'07_elf/run-001/input/ELFCAR')
    copy(SOURCE/'04_chgdiff/combined/run-001/output/CHGDIFF.vasp',base/'04_chgdiff/combined/run-001/output/CHGDIFF.vasp')


def snapshot(root):
    return {str(p.relative_to(root)):(p.stat().st_size,p.stat().st_mtime_ns) for p in root.rglob('*') if p.is_file()}


async def check(root):
    env=os.environ.copy();env['VASP_ANALYSIS_WORKSPACES_ROOT']=str(root)
    transport=StdioTransport(command=sys.executable,args=[str(ROOT/'linux/mcp/analysis/server.py')],env=env)
    async with Client(transport,timeout=240) as client:
        names={t.name for t in await client.list_tools()}
        assert len(names)==11,names
        assert not any(word in name for name in names for word in ('submit','cancel','delete','shell'))
        capabilities=(await client.call_tool('vasp_analysis_capabilities',{})).data
        assert len(capabilities['operations'])==10
        before=snapshot(root)
        for tool,args in [('vasp_check_structure',dict(project_id='Pd',stage='bader',run_id='run-001')),
                          ('vasp_check_results',dict(project_id='Pd',stage='band',run_id='run-001'))]:
            r=(await client.call_tool(tool,args)).data
            assert r['status']=='completed',r
        assert before==snapshot(root),'Read-only tool wrote files'
        print('11 tool contracts, read-only structure/results: PASS')
        bader=(await client.call_tool('vasp_analyze_bader',dict(project_id='Pd',run_id='run-001',groups=[dict(name='nearest_C',elements=['C'],center_elements=['Pd'],nearest_count=2)]))).data
        assert bader['status']=='completed',bader
        assert {g['name'] for g in bader['data']['groups'] if g['kind']=='element'}=={'Pd','C'}
        assert bader['data']['groups'][-1]['count']==2
        print('Real Pd Bader: all-element base + periodic nearest 2 C: PASS')
        for tool,batch in [('dos','111-total-DOS'),('dos','114-selected-atoms-Pd-C'),('dos','115-selected-orbitals-Pd-d-C-p'),('band','211-band'),('cohp',None),('elf',None),('chgdiff',None)]:
            args=dict(project_id='Pd',run_id='run-001')
            if batch:args['export_id']=batch
            r=(await client.call_tool('vasp_analysis_plot_'+tool,args)).data
            assert r['status']=='completed',r
            images=[Path(p) for p in r['files'] if p.endswith('.png')]
            assert images and all(p.is_file() and p.stat().st_size for p in images),r
            assert all(p.is_relative_to(root/'Pd') and 'output' in p.parts for p in images)
            print(tool,batch or '',len(images),'real PNG(s): PASS')
        before=snapshot(root)
        for tool,args in [('vasp_analysis_plot_dos',dict(project_id='Pd',run_id='run-001',export_id='../escape')),
                          ('vasp_check_structure',dict(project_id='Pd',stage='band',run_id='../run-001')),
                          ('vasp_extract_dos',dict(project_id='Pd',run_id='run-001',requests=[dict(task='115',selections=[dict(atoms='999999',orbitals='D')])]))]:
            r=(await client.call_tool(tool,args)).data
            assert r['status']=='failed' and r['error']['code']=='invalid_request',r
        assert before==snapshot(root),'Invalid request wrote files'
        print('Traversal and atom range rejection before any write/network: PASS')
        for p in root.rglob('*'):
            assert p.name!='README.md'
            if p.is_file() and p.parent.name=='run-001':raise AssertionError('Unclassified run-root file: '+str(p))
        print('Output/log directory rules: PASS')


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);fixture(root);asyncio.run(check(root))
    for p,digest in ORIGINALS.items():assert hashlib.sha256(p.read_bytes()).hexdigest()==digest,p
    print('ALL ANALYSIS MCP CHECKS PASSED; original Pd files unchanged, no extraction/submission performed')


if __name__=='__main__':main()
