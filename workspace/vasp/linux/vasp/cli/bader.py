"""Bader charge analysis - one-shot (like vaspkit).

Usage:
    s_vasp_bader <project_id>

Steps (all on remote server, no big file transfer):
    1. Read latest 04_chgdiff run on remote, copy CHGCAR/AECCAR0/AECCAR2/POTCAR
       into 03_bader/<run>/.
    2. Run `chgsum.pl AECCAR0 AECCAR2` to build CHGCAR_sum (the atomic reference
       charge density).
    3. Run `bader CHGCAR -ref CHGCAR_sum` on remote (auto-detects valence from
       POTCAR). Using the AECCAR-sum reference gives atom-resolved charges that
       match the valence electrons more cleanly than raw CHGCAR alone.
    4. Save ZVAL.txt (grep ZVAL POTCAR).
    5. Download ACF.dat / BCF.dat / ZVAL.txt to local.
    6. Always report every element; append optional atom/neighbor groups.

Output:
    workspaces/<project>/03_bader/<run>/output/{ACF,BCF}.dat, ZVAL.txt
    output/analysis/analysis-NNN/{report.txt,atoms.tsv,groups.tsv,analysis.json}
    .run/logs/analysis/analysis-NNN.json records selections and source hashes.
"""

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"


def header(title: str) -> None:
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)


def step(msg: str) -> None:
    print(f"  · {msg}")


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def warn(msg: str) -> None:
    print(f"  ⚠ {msg}")


def fail(msg: str) -> None:
    print(f"  ✗ {msg}")


def run_server_exec(cmd: str, timeout: int = 600) -> tuple[int, str, str]:
    """Run a single shell command via server_sync.py exec."""
    try:
        result = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "exec", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"连接服务器超时（{timeout} 秒）"
    out = result.stdout or ""
    err = result.stderr or ""
    if out.startswith("$ "):
        out = out.split("\n", 1)[1] if "\n" in out else ""
    return result.returncode, out, err


def download_file(remote_path: str, local_path: Path, timeout: int = 600) -> bool:
    """Download (lightweight, no progress)."""
    try:
        result = subprocess.run(
            [sys.executable, str(SERVER_SYNC), "download",
             remote_path, "--local", str(local_path)],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def load_project(project_id: str) -> dict:
    from core import project as project_module
    return project_module.load(project_id)


def next_bader_run_id(project_id: str) -> str:
    """下一个可用的 03_bader run-xxx(不存在或新编号)。"""
    from core import project as project_module
    base = project_module.local_project_root(project_id) / "03_bader"
    if not base.exists():
        return "run-001"
    runs = sorted(
        [p.name for p in base.iterdir() if p.is_dir() and p.name.startswith("run-")],
        key=lambda v: int(v.split("-", 1)[1]),
    )
    if not runs:
        return "run-001"
    last = runs[-1]
    return f"run-{int(last.split('-', 1)[1]) + 1:03d}"


def find_latest_chgdiff_run(project_id: str) -> tuple[str, str]:
    """返回 (run_id, remote_chgdir) - 04_chgdiff/combined/ 下最新且 CHGCAR/POTCAR 齐全的 run。"""
    project = load_project(project_id)
    remote_root = project.get("remote_root") or (
        f"{project.get('remote_base', '/public/home/YOUR_ACCOUNT/ExampleGroup')}/{project_id}"
    )
    chgdir = f"{remote_root}/04_chgdiff/combined"
    rc, out, _ = run_server_exec(
        f"test -d {shlex.quote(chgdir)} && ls -d {shlex.quote(chgdir)}/run-* 2>/dev/null"
        f" | xargs -n1 basename | sort || true",
        timeout=30,
    )
    runs = sorted([r for r in out.split() if r.startswith("run-")],
                  key=lambda v: int(v.split("-", 1)[1]))
    for r in reversed(runs):
        chk = (f"test -s {shlex.quote(chgdir + '/' + r)}/CHGCAR && "
               f"test -s {shlex.quote(chgdir + '/' + r)}/POTCAR && "
               f"echo OK || echo MISSING")
        rc2, out2, _ = run_server_exec(chk, timeout=30)
        if "OK" in out2:
            return r, f"{chgdir}/{r}"
    raise FileNotFoundError("没有可用的差分电荷源 run")


def run_full_bader(project_id: str) -> int:
    from postprocess.extractors.bader import extract
    source_run, _ = find_latest_chgdiff_run(project_id)
    result = extract(project_id, next_bader_run_id(project_id), source_run)
    return 0 if result['ok'] else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Bader 电荷分析(服务器侧计算,一键完成)"
    )
    ap.add_argument("project_id", help="项目名,对应 workspaces/<name>/")
    ap.add_argument('--analyze', action='store_true', help='仅分析本地 run：全部元素基础统计加可选补充分组，不重新计算')
    ap.add_argument('--run', help='待分析 Bader run，例如 run-001')
    ap.add_argument('--atoms', help='原子编号，例如 1,3,5-8')
    ap.add_argument('--elements', nargs='+', help='追加元素分组，例如 C；全部元素基础统计始终保留')
    ap.add_argument('--center-atoms', help='邻近分析的中心原子编号')
    ap.add_argument('--center-elements', nargs='+', help='邻近分析的中心元素，例如 Ru')
    ap.add_argument('--cutoff', type=float, help='邻近距离阈值，单位 Å，需明确指定')
    ap.add_argument('--nearest', type=int, help='每个中心最近的 N 个候选原子，与 --cutoff 互斥')
    ap.add_argument("--advanced",action="store_true",help="原 Bader 一键分析")
    args = ap.parse_args()
    filters = any(value is not None for value in (args.atoms,args.elements,args.center_atoms,args.center_elements,args.cutoff,args.nearest))
    if args.analyze:
        if not args.run:ap.error('--analyze 必须指定 --run')
        from postprocess.analysis.bader_analysis import analyze_project
        groups = None
        if filters:
            group = {'name':'selected'}
            for key,value in [('atoms',args.atoms),('elements',args.elements),('center_atoms',args.center_atoms),('center_elements',args.center_elements),('cutoff_angstrom',args.cutoff),('nearest_count',args.nearest)]:
                if value is not None:group[key]=value
            groups = [group]
        try:
            analyze_project(args.project_id,args.run,groups)
            return 0
        except (ValueError,OSError) as exc:
            print('分析失败：'+str(exc));return 1
    if args.run or filters:ap.error('选择参数仅用于 --analyze，不会隐式启动新计算')
    if args.advanced:return run_full_bader(args.project_id)
    from cli.workflow_menu import menu
    return menu(args.project_id,'bader',lambda:run_full_bader(args.project_id))


if __name__ == "__main__":
    sys.exit(main())
