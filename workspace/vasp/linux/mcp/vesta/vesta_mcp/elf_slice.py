"""Native VESTA 2D Data Display raster export (generic service capability).

The slice export itself is a VESTA capability and lives in the base service.
Layout rules belong to the calling project: pass a layout mapping explicitly or
point VESTA_ELF_LAYOUT at a JSON file holding a "layout" object.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import struct
import subprocess

DEFAULT_LAYOUT = {'window_width': 1800, 'window_height': 1000,
                   'zoom_out_percent': 10, 'zoom_out_steps': 2}


def native_source() -> Path:
    """Locate the native helper that drives the VESTA GTK state machine."""
    override = os.environ.get('VESTA_2D_NATIVE')
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f'VESTA_2D_NATIVE 指向的文件不存在：{path}')
        return path
    return Path(__file__).resolve().parents[1]/'native/vesta_2d.c'


def resolve_layout(layout=None) -> dict:
    """Project layout wins, then VESTA_ELF_LAYOUT, then the service default."""
    if layout:
        return dict(layout)
    configured = os.environ.get('VESTA_ELF_LAYOUT')
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f'VESTA_ELF_LAYOUT 指向的文件不存在：{path}')
        data = json.loads(path.read_text(encoding='utf-8'))
        return dict(data.get('layout') or data)
    return dict(DEFAULT_LAYOUT)


def export_slice(input_path, output_path, distance_angstrom, fractional_c, scale=4, layout=None):
    from vesta_mcp.runner import _child_env, _select_display, vesta_gui
    source = Path(input_path).expanduser().resolve()
    target = Path(output_path).expanduser().resolve()
    if not source.is_file() or target.suffix.lower() != '.png' or not target.parent.is_dir():
        raise ValueError('ELFCAR 或 PNG 输出目录无效')
    if target.exists():
        raise FileExistsError('拒绝覆盖已有图片：' + str(target))
    if not all(math.isfinite(x) for x in (distance_angstrom, fractional_c, scale)) \
            or not 0 <= fractional_c <= 1 or not 1 <= scale <= 12:
        raise ValueError('切片参数或导出比例无效')
    code = native_source()
    digest = hashlib.sha256(code.read_bytes()).hexdigest()[:16]
    cache = Path.home()/'.cache/vasp-research-agent'
    cache.mkdir(parents=True, exist_ok=True)
    library = cache/('vesta-2d-' + digest + '.so')
    if not library.exists():
        temporary = library.with_suffix(f'.{os.getpid()}.tmp.so')
        subprocess.run(['gcc', '-shared', '-fPIC', '-o', str(temporary), str(code), '-ldl'],
                       check=True, capture_output=True, text=True)
        temporary.replace(library)
    layout = resolve_layout(layout)
    env = _child_env()
    _select_display(env, 'x11')
    # GTK state-machine runs only in this short-lived VESTA process.
    env.update(GDK_SCALE='1', GDK_DPI_SCALE='1', LD_PRELOAD=str(library),
               VESTA_2D_OUTPUT=str(target),
               VESTA_2D_DISTANCE=format(distance_angstrom, '.12g'),
               VESTA_2D_FRACTION=format(fractional_c, '.12g'),
               VESTA_2D_SCALE=str(scale),
               VESTA_2D_WINDOW_WIDTH=str(layout.get('window_width', 1800)),
               VESTA_2D_WINDOW_HEIGHT=str(layout.get('window_height', 1000)),
               VESTA_2D_ZOOM_OUT_PERCENT=str(layout.get('zoom_out_percent', 10)),
               VESTA_2D_ZOOM_OUT_STEPS=str(layout.get('zoom_out_steps', 2)))
    proc = subprocess.Popen([str(vesta_gui()), str(source)], env=env, cwd=target.parent,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=55)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        stdout, stderr = proc.communicate()
        return {'ok': False, 'failure': 'VESTA 二维切片导出超时',
                'stdout': stdout[-12000:], 'stderr': stderr[-12000:]}
    ok = proc.returncode == 0 and target.is_file() and 'VESTA_2D_SAVED' in stderr
    size = None
    if ok:
        with target.open('rb') as handle:
            head = handle.read(24)
        ok = head[:8] == b'\x89PNG\r\n\x1a\n'
        if ok:
            size = list(struct.unpack('>II', head[16:24]))
    return {'ok': ok, 'exit_code': proc.returncode, 'output_path': str(target), 'pixels': size,
            'method': 'VESTA Utilities -> 2D Data Display -> Slice -> Export Raster Image',
            'hkl': [0, 0, 1], 'distance_angstrom': distance_angstrom,
            'fractional_c': fractional_c, 'scale': scale, 'layout': layout,
            'stdout': stdout[-12000:], 'stderr': stderr[-12000:]}
