"""Measure native ELF image layout without modifying pixels or field data."""
from pathlib import Path
import numpy as np
from PIL import Image


def inspect_layout(path):
    with Image.open(Path(path)) as image:
        pixels=np.asarray(image.convert('RGB'))
    colored=(np.ptp(pixels.astype(np.int16),axis=2)>70)&(pixels.max(axis=2)>120)
    columns=np.flatnonzero(colored.sum(axis=0)>3)
    if not len(columns):raise ValueError('图片没有可识别的 ELF 色标或切片')
    groups=np.split(columns,np.where(np.diff(columns)>1)[0]+1)
    groups=[g for g in groups if len(g)>5]
    if len(groups)!=2:raise ValueError('无法可靠分离左侧色标与右侧切片，需人工检查')
    boxes=[]
    for group in groups:
        yy,_=np.where(colored[:,group]);boxes.append([int(group[0]),int(yy.min()),int(group[-1]),int(yy.max())])
    bar,slice_box=boxes
    bar_height=bar[3]-bar[1]+1;slice_height=slice_box[3]-slice_box[1]+1
    ratio=slice_height/bar_height;gap=slice_box[0]-bar[2]-1
    alignment=max(abs(bar[1]-slice_box[1]),abs(bar[3]-slice_box[3]))/bar_height
    return {'colorbar_bounds':bar,'slice_bounds':slice_box,'slice_to_colorbar_height_ratio':ratio,
        'gap_pixels':gap,'gap_to_colorbar_height_ratio':gap/bar_height,'vertical_misalignment_ratio':alignment,
        'accepted':bool(.91<=ratio<=.95 and .10<=gap/bar_height<=.45 and alignment<=.06)}
