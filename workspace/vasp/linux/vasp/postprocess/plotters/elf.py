"""Native VESTA 2D slice export through the installed stdio MCP server."""
import json
import math
import os
import subprocess
from pathlib import Path
from core import project,run


def choose_slice(source):
    from ase.io.vasp import read_vasp_configuration
    import numpy as np
    # Reading an ELFCAR as plain POSCAR misinterprets its grid as velocities.
    with Path(source).open() as stream:atoms=read_vasp_configuration(stream)
    cell=atoms.cell.array
    normal=np.cross(cell[0],cell[1]);normal/=np.linalg.norm(normal)
    if np.dot(normal,cell[2])<0:normal=-normal
    spacing=float(np.dot(normal,cell[2]))
    heights=atoms.positions@normal
    if float(np.ptp(heights))>0.15:
        raise ValueError('结构不共面，不能盲用 (001)；需根据金属与邻近 C 重新选取切片')
    distance=float(np.median(heights));fraction=distance/spacing
    return {'hkl':[0,0,1],'fractional_c':fraction,'distance_angstrom':distance,
        'elf_range':[0,1],'selection':'structure_based','height_spread_angstrom':float(np.ptp(heights)),
        'reason':'完整体系原子共面，(001) 切片同时穿过金属和碳骨架'}


def render(project_id,run_id,width=3200,height=2400):
    if project.sanitize_project_id(project_id)!=project_id or not run.RUN_RE.fullmatch(run_id):
        raise ValueError('项目名或 ELF run 无效')
    if not 256<=width<=6000 or not 256<=height<=6000:raise ValueError('目标像素应为 256–6000')
    folder=run.run_path(project.local_project_root(project_id),'elf',run_id)
    manifest=run.read_manifest(folder);source=run.input_dir(folder)/'ELFCAR'
    if not source.is_file() or run.sha256(source)!=manifest['elfcar']['sha256']:raise ValueError('ELFCAR 来源校验失败')
    selection=choose_slice(source)
    from core.service_env import service_python
    python=service_python('vesta')
    out=run.output_dir(folder)/'vesta';logs=run.log_dir(folder)/'vesta'
    out.mkdir(parents=True,exist_ok=True);logs.mkdir(parents=True,exist_ok=True)
    index=1
    while True:
        name='ELF-2D' if index==1 else f'ELF-2D-{index}'
        target=out/(name+'.png');report_path=logs/(name+'.json')
        if not target.exists() and not report_path.exists():break
        index+=1
    scale=max(3,math.ceil(max(width/1511,height/909)))
    if scale>12:raise ValueError('目标分辨率超出当前 VESTA 原生导出比例上限')
    bridge=Path(__file__).resolve().parents[1]/'backends/vesta/vesta_mcp_bridge.py'
    proc=subprocess.run([str(python),str(bridge),str(source.resolve()),str(target.resolve()),
        str(selection['distance_angstrom']),str(selection['fractional_c']),str(scale)],
        capture_output=True,text=True,timeout=80)
    report=dict(tool='vesta_elf_slice',transport='MCP stdio',source='input/ELFCAR',slice=selection,
        created_at=run.now(),returncode=proc.returncode,stdout=proc.stdout,stderr=proc.stderr)
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    if proc.returncode or not target.is_file() or not target.stat().st_size:
        raise RuntimeError('VESTA 二维切片导出失败，请查看 '+str(report_path))
    from PIL import Image
    with Image.open(target) as image:
        pixels=image.size
        if pixels[0]<width or pixels[1]<height:raise RuntimeError('VESTA 原生切片未达到目标像素，未放大图片')
    from postprocess.analysis.elf_layout import inspect_layout
    layout_check=inspect_layout(target)
    report['layout_check']=layout_check
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    if not layout_check['accepted']:
        raise RuntimeError('色标与切片的高度或间距未达到规范，请查看 '+str(report_path))
    manifest.setdefault('images',[]).append({'path':str(target.relative_to(folder)),
        'log':str(report_path.relative_to(folder)),'width':pixels[0],'height':pixels[1],
        'slice':selection,'layout_check':layout_check,'created_at':run.now()})
    manifest.update(status='completed',slice=selection)
    manifest['timestamps']['completed_at']=run.now();run.write_manifest(folder,manifest)
    print(f'VESTA MCP 二维切片已保存：{target}（{pixels[0]}×{pixels[1]}）')
    return target
