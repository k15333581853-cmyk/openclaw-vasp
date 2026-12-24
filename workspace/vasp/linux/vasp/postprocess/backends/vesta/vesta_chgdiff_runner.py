"""Native VESTA raster export, exposed by the project MCP extension."""
import os
from pathlib import Path
import signal
import subprocess


def export_density(input_path, output_path, library_path, profile_path, scale=6):
    from vesta_mcp.runner import _child_env, _select_display, vesta_gui
    source=Path(input_path).resolve();target=Path(output_path).resolve()
    library=Path(library_path).resolve();profile=Path(profile_path).resolve()
    if not source.is_file() or not library.is_file() or not (profile/'style/default.ini').is_file():
        raise ValueError('缺少差分密度、原生导出组件或独立 VESTA 配置')
    if target.suffix.lower()!='.png' or not target.parent.is_dir():raise ValueError('PNG 输出路径无效')
    if target.exists():raise FileExistsError('拒绝覆盖已有图片：'+str(target))
    if not isinstance(scale,int) or not 1<=scale<=12:raise ValueError('导出比例必须为 1–12 的整数')
    env=_child_env();_select_display(env,'x11')
    env.update(GDK_SCALE='1',GDK_DPI_SCALE='1',LD_PRELOAD=str(library),
               VESTA_PREF=str(profile),VESTA_CHGDIFF_OUTPUT=str(target),VESTA_CHGDIFF_SCALE=str(scale),VESTA_CHGDIFF_ZOOM_STEPS=os.environ.get('VESTA_CHGDIFF_ZOOM_STEPS','0'))
    proc=subprocess.Popen([str(vesta_gui()),str(source)],env=env,cwd=target.parent,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
    try:stdout,stderr=proc.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid,signal.SIGKILL);stdout,stderr=proc.communicate()
        return dict(ok=False,error='VESTA 原生导出超时',stdout=stdout[-12000:],stderr=stderr[-12000:])
    return dict(ok=proc.returncode==0 and target.is_file() and 'VESTA_CHGDIFF_SAVED' in stderr,
                exit_code=proc.returncode,output_path=str(target),scale=scale,
                method='VESTA File -> Export Raster Image',display='VESTA native default yellow/cyan isosurfaces',
                stdout=stdout[-12000:],stderr=stderr[-12000:])
