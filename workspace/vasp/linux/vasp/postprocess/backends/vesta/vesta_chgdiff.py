"""Native yellow/cyan charge-density-difference isosurfaces via VESTA MCP."""
import json
import os
import re
import math
import subprocess
import shutil
import uuid
from pathlib import Path

import numpy as np
from ase.calculators.vasp import VaspChargeDensity
from core import run

CONFIG = Path(__file__).resolve().parents[3]/'config/chgdiff_plot.json'


def native_library():
    source=Path(__file__).with_name('vesta_chgdiff_native.c')
    cache=Path.home()/'.cache/vasp-research-agent/vesta'
    cache.mkdir(parents=True,exist_ok=True)
    library=cache/('chgdiff-'+run.sha256(source)[:16]+'.so')
    if not library.is_file():
        temporary=library.with_name(library.name+'.'+uuid.uuid4().hex)
        try:
            subprocess.run(['cc','-shared','-fPIC','-O2',str(source),'-o',str(temporary),'-ldl'],
                           check=True,capture_output=True,text=True)
            temporary.replace(library)
        finally:temporary.unlink(missing_ok=True)
    return library


def inspect_image(path):
    from PIL import Image
    with Image.open(path) as image:
        a=np.asarray(image.convert('RGB')).astype(int)
        size=list(image.size)
    yellow=int(((a[:,:,0]>150)&(a[:,:,1]>130)&(a[:,:,2]<110)).sum())
    cyan=int(((a[:,:,2]>100)&(a[:,:,1]>100)&(a[:,:,0]<130)).sum())
    if yellow<100 or cyan<300:
        raise RuntimeError('VESTA 图片缺少足够的黄色/青色等值面，不能标记出图成功')
    return dict(pixels=size,yellow_pixels=yellow,cyan_pixels=cyan)


def clear_empty_plots(folder):
    """Delete output directories that hold no published figure, so they never occupy a number."""
    outputs=Path(folder)/'output/vesta'
    removed=[]
    for path in outputs.glob('plot-*'):
        if path.is_dir() and not (path/'CHGDIFF.png').is_file():
            shutil.rmtree(path);removed.append(path.name)
    return removed


def next_plot_number(folder):
    """Number published figures only, so a failed attempt consumes no number."""
    outputs=Path(folder)/'output/vesta'
    numbers=[]
    for path in outputs.glob('plot-*'):
        match=re.fullmatch(r'plot-(\d+)',path.name)
        if match and path.is_dir() and (path/'CHGDIFF.png').is_file():
            numbers.append(int(match.group(1)))
    return max(numbers,default=0)+1


def reserve_attempt(folder, number):
    """Create the log place of one attempt; the image is published only on success."""
    logs=run.log_dir(folder)/'vesta-chgdiff'
    logs.mkdir(parents=True,exist_ok=True)
    record=logs/f'plot-{number:03d}'
    record.mkdir(parents=True,exist_ok=True)
    attempt=1
    while True:
        current=record/f'attempt-{attempt:02d}'
        try:
            current.mkdir(exist_ok=False)
        except FileExistsError:
            attempt+=1;continue
        return current


def publish(folder, number, image):
    """Move the verified image into its numbered output directory."""
    outputs=Path(folder)/'output/vesta'
    outputs.mkdir(parents=True,exist_ok=True)
    target=outputs/f'plot-{number:03d}'
    target.mkdir(exist_ok=False)
    destination=target/Path(image).name
    try:
        Path(image).replace(destination)
    except OSError:
        target.rmdir();raise
    return destination


def threshold_document(folder, image, source, density_range, config):
    """Write the threshold note shipped with one exported figure."""
    from ase.units import Bohr
    image=Path(image)
    if not image.is_file():raise FileNotFoundError('缺少已发布的等值面图，不能单独写阈值说明')
    number=image.parent.name
    low,high=density_range
    target=image.parent/'THRESHOLD.md'
    text=f"""# 04 差分电荷等值面图 阈值说明（{number}）

- 数据来源：`output/CHGDIFF.vasp`，sha256 `{run.sha256(source)}`
- 所属 run：`{Path(folder).name}`；生成时间：{run.now()}
- 阈值策略：**由 VESTA 原生自动选择**（`isovalue_mode = {config.get('isovalue_mode')}`）。
  程序只负责出图，不写入固定阈值，也不把未生效的阈值记为已应用。
- 单位约定：VESTA 内部的密度值 F = CHGDIFF.vasp 原始网格值 ÷ 晶胞体积(bohr³)；
  由 F 换算成 e/Å³ 需**除以** Bohr³ = {Bohr**3:.6f}（等价于乘 {1/Bohr**3:.4f}）；反向换算（e/Å³ → F）则乘 Bohr³。
- 本图对应差分密度范围：{low:.6g} ~ {high:.6g} e/Å³
  （等价 F 范围 {low*Bohr**3:.6g} ~ {high*Bohr**3:.6g}）。
- 颜色含义：黄色 = 电子积累，青色 = 电子耗尽。
- 定量用途：本图只用于观察电荷积累/耗尽的空间分布；转移电荷量请用差分密度积分或 03 Bader 分析。
- 通用说明：`linux/vasp/CHGDIFF_THRESHOLD.md`；
  调用、阈值策略快照与布局记录：`.run/logs/vesta-chgdiff/{number}/attempt-*/render.json`。
"""
    target.write_text(text,encoding='utf-8')
    return target


def render(folder):
    folder=Path(folder).resolve();source=folder/'output/CHGDIFF.vasp'
    manifest=run.read_manifest(folder)
    if manifest.get('stage') not in ('chgdiff','04_chgdiff') or manifest.get('run_id')!=folder.name:
        raise ValueError('差分 run 元数据不匹配')
    config=json.loads(CONFIG.read_text())
    if config['isovalue_mode']!='vesta_native_default':raise ValueError('当前仅支持 VESTA 原生默认等值面')
    data=VaspChargeDensity(str(source))
    if len(data.chg)!=1 or not np.isfinite(data.chg[0]).all():raise ValueError('必须是单个有效的总差分电荷网格')
    low,high=float(data.chg[0].min()),float(data.chg[0].max())
    if not low < 0 < high:
        raise ValueError('差分数据必须同时包含正负值')
    removed=clear_empty_plots(folder)
    number=next_plot_number(folder)
    logs=reserve_attempt(folder,number)
    target=logs/'CHGDIFF.png'  # 暂存；通过检查后才移入 output/vesta/plot-NNN/
    from core.service_env import service_python
    python=service_python('vesta')
    env=os.environ.copy();env.pop('LD_PRELOAD',None);library=native_library()
    # Each invocation uses a private copy of native preferences; never change the user's settings.
    home=Path(os.environ.get('VESTA_HOME',str(Path.home()/'.local/opt/VESTA')))
    profile=logs/'pref';(profile/'style').mkdir(parents=True)
    (profile/'tmp').mkdir()
    for name in ('VESTA.ini',):
        if (home/name).is_file():shutil.copy2(home/name,profile/name)
    shutil.copytree(home/'style',profile/'style',dirs_exist_ok=True)
    style=profile/'style/default.ini'
    text=style.read_text()
    text=re.sub(r'COMPS\s+\d+', 'COMPS '+str(int(config.get('show_compass',False))), text)
    text=re.sub(r'(UCOLP\s*\n\s*\d+\s+)\d+', r'\g<1>'+str(int(config.get('show_unit_cell',False))), text)
    style.write_text(text)
    report=dict(tool='vesta_chgdiff_plot',transport='MCP stdio',source='output/CHGDIFF.vasp',
                source_sha256=run.sha256(source),config=config,source_run=folder.name,
                density_range_e_per_angstrom3=[low,high],
                isovalue_mode='VESTA native default (automatically chosen by VESTA; no fixed threshold claimed)',
                plot_number=number,attempt_dir=str(logs.relative_to(folder)),
                removed_empty_outputs=removed,
                created_at=run.now(),status='running')
    record=logs/'render.json'
    try:
        from postprocess.plotters.figure_layout import content_layout
        steps=0;attempts=[];policy=config['layout']
        lower,upper=policy['accepted_occupancy'];minimum_margin=policy['minimum_margin']
        for attempt in range(4):
            env['VESTA_CHGDIFF_ZOOM_STEPS']=str(steps)
            proc=subprocess.run([str(python),str(Path(__file__).with_name('vesta_chgdiff_bridge.py')),
                                 str(source),str(target),str(logs/f'mcp-{attempt+1}.json'),str(library),str(profile),str(config['export_scale'])],
                                env=env,capture_output=True,text=True,timeout=150)
            report.update(returncode=proc.returncode,stdout=proc.stdout,stderr=proc.stderr)
            if proc.returncode or not target.is_file():raise RuntimeError('VESTA MCP 导出失败，详见 '+str(logs))
            layout=content_layout(target,lower,upper,minimum_margin)
            attempts.append(dict(zoom_steps=steps,layout=layout))
            report['layout_attempts']=attempts
            if layout['accepted']:break
            if attempt==3:raise RuntimeError('VESTA 自适应边距未达到要求，图片保留供检查')
            if layout['min_margin_fraction']<minimum_margin:
                steps-=3
            else:
                adjustment=round(math.log(policy['target_occupancy']/layout['max_axis_occupancy'])/math.log(1.1))
                steps+=adjustment or (1 if layout['max_axis_occupancy']<policy['target_occupancy'] else -1)
            if not -24<=steps<=24:raise RuntimeError('VESTA 缩放超出安全范围')
            # 预览图只留在本 run 的日志目录，成功后删除。
            target.rename(logs/f'preview-{attempt+1}.png')
        report['image_check']=inspect_image(target)
        report['layout_check']=layout
        for preview in logs.glob('preview-*.png'):preview.unlink()
        if run.sha256(source)!=report['source_sha256']:raise RuntimeError('绘图期间源数据发生变化')
        published=publish(folder,number,target)
        note=threshold_document(folder,published,source,(low,high),config)
        report.update(status='completed',image=str(published.relative_to(folder)),
                      threshold_document=str(note.relative_to(folder)))
    except Exception as exc:
        report.update(status='failed',error=str(exc));raise
    finally:record.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('VESTA 黄青差分电荷图：'+str(published))
    return report
