"""Real VESTA service check: environment, native helper, stdio, production export.

The check uses the service's own environment and a temporary workspace, so no
workspace run is touched and no VASP or LOBSTER job is submitted.

Usage:
    ELF_SOURCE=<ELFCAR> python linux/vasp/tests/mcp_vesta_check.py
        full acceptance: a real production ELF export is measured and required
    python linux/vasp/tests/mcp_vesta_check.py
        without a source the export is reported as SKIP and the exit code is 2,
        so a skipped run can never be mistaken for a passed one
    python linux/vasp/tests/mcp_vesta_check.py --allow-skip
        same, but exit code 0 for pipelines that allow an explicit skip
"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'linux'), str(ROOT/'linux/vasp')]

ELF_SOURCE = Path(os.environ.get('ELF_SOURCE', '')) if os.environ.get('ELF_SOURCE') else None
CHGDIFF_SOURCE = Path(os.environ.get('CHGDIFF_SOURCE', '')) if os.environ.get('CHGDIFF_SOURCE') else None
ALLOW_SKIP = '--allow-skip' in sys.argv

RESULTS = []


def record(name: str, status: str, detail: str = '') -> None:
    RESULTS.append((name, status, detail))
    print(f'{status:4s}  {name}' + (f'  —  {detail}' if detail else ''))


def check_environment() -> None:
    from core import service_env
    python = service_env.service_python('vesta')
    probe = subprocess.run([str(python), '-c',
                            'import vesta_mcp,sys;print(vesta_mcp.__file__);print(sys.version.split()[0])'],
                           capture_output=True, text=True, check=True)
    record('VESTA 服务环境', 'PASS', f'{python} | {probe.stdout.strip().replace(chr(10), " | ")}')
    legacy = service_env.legacy_env('vesta')
    if str(python).startswith(str(legacy)):
        raise SystemExit('服务解释器仍指向旧环境，检查 core/service_env.py')


def check_native_helper() -> None:
    probe = subprocess.run([str(service_python()), '-c',
                            'from vesta_mcp import elf_slice;print(elf_slice.native_source())'],
                           capture_output=True, text=True, check=True)
    source = Path(probe.stdout.strip())
    if not source.is_file():
        raise SystemExit(f'缺少原生辅助源码：{source}')
    out = Path(tempfile.mkdtemp())
    try:
        library = out/'probe.so'
        subprocess.run(['gcc', '-shared', '-fPIC', '-o', str(library), str(source), '-ldl'],
                       check=True, capture_output=True, text=True)
        if not library.stat().st_size:
            raise SystemExit('原生辅助库编译产物为空')
    finally:
        shutil.rmtree(out, ignore_errors=True)
    record('原生辅助源码', 'PASS', f'{source} 编译通过')


def service_python():
    from core import service_env
    return service_env.service_python('vesta')


async def check_stdio() -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from core import service_env
    params = StdioServerParameters(command=str(service_env.service_python('vesta')),
                                   args=['-m', 'vesta_mcp'],
                                   cwd=str(service_env.service_root('vesta')),
                                   env=os.environ.copy())
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = sorted(tool.name for tool in tools.tools)
    if 'vesta_elf_slice' not in names:
        raise SystemExit(f'ELF 工具未注册：{names}')
    record('VESTA stdio 握手', 'PASS', f'{len(names)} 个工具，含 vesta_elf_slice')


def check_production_interpreters() -> None:
    from core import service_env
    expected = service_env.service_python('vesta')
    for relative in ('linux/vasp/postprocess/plotters/elf.py',
                     'linux/vasp/postprocess/backends/vesta/vesta_chgdiff.py',
                     'linux/vasp/postprocess/backends/vesta/vesta_mcp_bridge.py',
                     'linux/vasp/postprocess/backends/vesta/vesta_chgdiff_bridge.py'):
        text = (ROOT/relative).read_text(encoding='utf-8')
        if "service_python('vesta')" not in text:
            raise SystemExit(f'{relative} 未使用共享解释器解析')
        if '.local/opt/vesta-mcp' in text:
            raise SystemExit(f'{relative} 仍写死旧 VESTA 环境')
    record('生产入口解释器', 'PASS', f'四个入口统一使用 {expected}')


def _elf_workspace(root: Path, source: Path) -> Path:
    """Build a temporary 07_elf run that the production entry can render."""
    from core import run as run_module
    folder = root/'Check/07_elf/run-001'
    (folder/'input').mkdir(parents=True)
    shutil.copy2(source, folder/'input/ELFCAR')
    manifest = {'project_id': 'Check', 'stage': 'elf', 'run_id': 'run-001', 'status': 'prepared',
                'elfcar': {'path': 'input/ELFCAR', 'sha256': run_module.sha256(folder/'input/ELFCAR')},
                'timestamps': {}}
    run_module.write_manifest(folder, manifest)
    return folder


def check_production_elf() -> None:
    """Render through the production entry and measure the produced image."""
    from PIL import Image
    from core import project, run as run_module
    from postprocess.analysis.elf_layout import inspect_layout
    from postprocess.plotters import elf
    if not ELF_SOURCE or not ELF_SOURCE.is_file():
        record('生产 ELF 出图与版式', 'SKIP',
               '未提供 ELF_SOURCE；完整验收必须给出真实 ELFCAR（这不是通过）')
        return
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        original_root = project.WORKSPACES_ROOT
        project.WORKSPACES_ROOT = root
        try:
            folder = _elf_workspace(root, ELF_SOURCE)
            target = elf.render('Check', 'run-001', width=3200, height=2400)
            with Image.open(target) as image:
                size = image.size
                image.verify()
        finally:
            project.WORKSPACES_ROOT = original_root
        measured = inspect_layout(target)
        if not measured['accepted']:
            raise SystemExit(f'实测版式未通过：{measured}')
        report = json.loads((folder/'.run/logs/vesta/ELF-2D.json').read_text(encoding='utf-8'))
        if not report.get('layout_check', {}).get('accepted'):
            raise SystemExit('生产入口未记录通过的版式检查')
    record('生产 ELF 出图与版式', 'PASS',
           f'{size[0]}×{size[1]}，实测比例 {measured["slice_to_colorbar_height_ratio"]:.4f}、'
           f'间距比 {measured["gap_to_colorbar_height_ratio"]:.4f}、'
           f'垂直错位 {measured["vertical_misalignment_ratio"]:.4f}')


def check_production_chgdiff() -> None:
    """Render through the production CHGDIFF entry and measure the layout."""
    from PIL import Image
    from core import project, run as run_module
    from postprocess.backends.vesta import vesta_chgdiff
    from postprocess.figure_layout import content_layout
    if not CHGDIFF_SOURCE or not CHGDIFF_SOURCE.is_file():
        record('生产 CHGDIFF 出图与版式', 'SKIP',
               '未提供 CHGDIFF_SOURCE；完整验收必须给出真实 CHGDIFF.vasp（这不是通过）')
        return
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        original_root = project.WORKSPACES_ROOT
        project.WORKSPACES_ROOT = root
        try:
            folder = root/'Check/04_chgdiff/combined/run-001'
            (folder/'output').mkdir(parents=True)
            shutil.copy2(CHGDIFF_SOURCE, folder/'output/CHGDIFF.vasp')
            run_module.write_manifest(folder, {'project_id': 'Check', 'stage': 'chgdiff',
                                               'run_id': 'run-001', 'status': 'prepared'})
            report = vesta_chgdiff.render(folder)
            image = Path(folder/report['image'])
            with Image.open(image) as opened:
                size = opened.size
                opened.verify()
            layout = content_layout(image, 0.76, 0.84, 0.07)
        finally:
            project.WORKSPACES_ROOT = original_root
    if not layout['accepted']:
        raise SystemExit(f'实测版式未通过：{layout}')
    record('生产 CHGDIFF 出图与版式', 'PASS',
           f'{size[0]}×{size[1]}，实测占比 {layout["max_axis_occupancy"]:.4f}、'
           f'边距 {layout["min_margin_fraction"]:.4f}')


def main() -> int:
    check_environment()
    check_native_helper()
    asyncio.run(check_stdio())
    check_production_interpreters()
    check_production_elf()
    check_production_chgdiff()
    skipped = [name for name, status, _ in RESULTS if status == 'SKIP']
    failed = [name for name, status, _ in RESULTS if status == 'FAIL']
    if failed:
        print('FAILED:', ', '.join(failed))
        return 1
    if skipped and not ALLOW_SKIP:
        print('SKIPPED (not a pass):', ', '.join(skipped))
        return 2
    print('ALL VESTA SERVICE CHECKS PASSED' if not skipped else
          'ALL RUN CHECKS PASSED; SKIPPED: ' + ', '.join(skipped))
    return 0


if __name__ == '__main__':
    sys.exit(main())
