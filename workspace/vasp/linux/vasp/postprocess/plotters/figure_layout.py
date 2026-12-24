"""Compact exports that include all Matplotlib labels and outside legends."""
import numpy as np
from PIL import Image


def save_figure(fig, target, dpi=300):
    # Tight bounds are computed from artists, including outside legends and labels.
    fig.canvas.draw()
    fig.savefig(target,dpi=dpi,bbox_inches='tight',pad_inches=.10,facecolor='white')


def content_layout(path, minimum=.78, maximum=.92, margin=.025):
    """Measure visible bounds only; never crop, stretch or edit image pixels."""
    with Image.open(path) as image:a=np.asarray(image.convert('RGB'))
    mask=np.min(a,axis=2)<240
    yy,xx=np.where(mask)
    if not len(xx):raise ValueError('导出图片为空白')
    h,w=mask.shape
    box=[int(xx.min()),int(yy.min()),int(xx.max())+1,int(yy.max())+1]
    occupancy=max((box[2]-box[0])/w,(box[3]-box[1])/h)
    actual_margin=min(box[0]/w,box[1]/h,(w-box[2])/w,(h-box[3])/h)
    return dict(bounds=box,pixels=[w,h],max_axis_occupancy=occupancy,min_margin_fraction=actual_margin,
                accepted=bool(minimum<=occupancy<=maximum and actual_margin>=margin))
