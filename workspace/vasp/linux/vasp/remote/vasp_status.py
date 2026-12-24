#!/usr/bin/env python3
"""
vasp_status.py - 查看 VASP 任务状态

显示:
  - PBS 队列状态(qstat)
  - OUTCAR 进度(已运行的离子步数 + 最后能量)
  - OSZICAR 收敛情况
  - 文件大小(看是否还在写)

用法:
  python3 vasp_status.py                 # 查看自己的所有作业
  python3 vasp_status.py 8728            # 查看指定 jobid
  python3 vasp_status.py au-graphdiyne   # 按目录名查
  python3 vasp_status.py --follow 5      # 每 5 秒刷新
"""

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
DEFAULT_REMOTE_BASE = "/public/home/YOUR_ACCOUNT"


def run_server(*args):
    cmd = ["python3", str(SERVER_SYNC), "exec"] + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    out = r.stdout
    # 去掉命令回显行(以 "$ " 开头)
    lines = out.splitlines()
    if lines and lines[0].startswith("$ "):
        lines = lines[1:]
    return "\n".join(lines)


def parse_qstat(output):
    """解析 qstat 输出,提取作业信息。"""
    jobs = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("Job id") or "---" in line:
            continue
        # qstat 格式: JobID  Username  Queue  Jobname  SessID  NDS  TSK  Memory  Time  S  Time
        parts = line.split()
        if len(parts) >= 10 and parts[0][0].isdigit():
            try:
                jobid = parts[0]
                user = parts[1]
                state = parts[9] if len(parts) > 9 else "?"
                jobs.append({
                    "jobid": jobid,
                    "user": user,
                    "state": state,
                    "raw": line,
                })
            except (IndexError, ValueError):
                continue
    return jobs


def header(t):
    print()
    print("=" * 60)
    print(f"  {t}")
    print("=" * 60)


def show_status(job_filter=None, remote_dir=None, follow=None):
    """主显示函数。"""
    # 1. qstat
    header("PBS 作业状态")
    qstat_out = run_server("qstat -u $USER 2>&1")
    jobs = parse_qstat(qstat_out)
    if not jobs:
        print("  没有运行中的作业(qstat 空)")
    else:
        for j in jobs:
            marker = " ←" if job_filter and (job_filter in j["jobid"] or job_filter in j["raw"]) else ""
            print(f"  {j['raw']}{marker}")

    # 2. 如果指定了 jobid 或目录,显示详细信息
    target_dir = None
    if remote_dir:
        target_dir = remote_dir
    elif job_filter and re.match(r"^\d+", job_filter):
        # 是 jobid,从 PBS 输出找
        pass
    elif job_filter:
        # 当作目录名
        target_dir = f"{DEFAULT_REMOTE_BASE}/{job_filter}"

    if target_dir:
        header(f"作业目录详情: {target_dir}")
        # 文件列表
        ls_out = run_server(f"ls -la {target_dir} 2>&1")
        print(f"  文件:")
        for line in ls_out.splitlines()[:25]:
            print(f"    {line}")

        # OSZICAR 收敛情况
        oszicar = run_server(f"tail -20 {target_dir}/OSZICAR 2>&1")
        if oszicar.strip():
            print()
            print(f"  OSZICAR(能量收敛):")
            for line in oszicar.splitlines()[-12:]:
                print(f"    {line}")
        else:
            # OSZICAR 还没有内容,看 SCF 进度
            print()
            print(f"  OSZICAR:尚未产出(还在 SCF 阶段)")

        # OUTCAR 关键信息
        outcar = run_server(f"grep -E 'NION|energy|Total|E0|EDI' {target_dir}/OUTCAR 2>&1 | tail -10")
        if outcar.strip():
            print()
            print(f"  OUTCAR(最近几步):")
            for line in outcar.splitlines()[-8:]:
                print(f"    {line}")

        # SCF 迭代进度
        scf = run_server(f"grep -E 'Iteration|NELM|energy' {target_dir}/OUTCAR 2>&1 | tail -15")
        if scf.strip():
            ion_steps = run_server(f"grep -c 'Iteration' {target_dir}/OUTCAR 2>&1").strip()
            print()
            print(f"  SCF/离子步进度:")
            print(f"    已完成离子步数: {ion_steps}")
            for line in scf.splitlines()[-5:]:
                print(f"    {line}")

        # 是否还在运行(看 vasp.out 末尾)
        vasp_out = run_server(f"tail -3 {target_dir}/vasp.out 2>&1")
        if vasp_out.strip():
            print()
            print(f"  vasp.out(末尾 3 行):")
            for line in vasp_out.splitlines()[-3:]:
                print(f"    {line}")

        # 判定状态
        vasp_out_full = run_server(f"cat {target_dir}/vasp.out 2>&1")
        is_running = "running on" in vasp_out_full or "Iteration" in vasp_out_full
        is_finished = "reached required accuracy" in vasp_out_full or "General timing" in vasp_out_full

        # 找最后一行 free energy
        free_e = run_server(f"grep 'free  energy' {target_dir}/OUTCAR 2>&1 | tail -3")
        if free_e.strip():
            print()
            print(f"  最近能量:")
            for line in free_e.splitlines():
                print(f"    {line.strip()}")

        if is_finished:
            print(f"\n  ✓ 状态:已完成 ✓")
        elif is_running:
            print(f"\n  ✓ 状态:运行中...")
        else:
            print(f"\n  ? 状态:未知(检查文件)")

    # 3. follow 模式
    if follow:
        print(f"\n  每 {follow} 秒刷新(Ctrl+C 退出)...")
        try:
            while True:
                time.sleep(follow)
                print("\n" + "=" * 60)
                print(f"  刷新 @ {time.strftime('%H:%M:%S')}")
                print("=" * 60)
                show_status(job_filter=job_filter, remote_dir=remote_dir)
        except KeyboardInterrupt:
            print("\n停止")


def main():
    ap = argparse.ArgumentParser(description="VASP 任务状态")
    ap.add_argument("filter", nargs="?", help="jobid 或目录名")
    ap.add_argument("--remote-dir", "-d", help="完整远程目录路径")
    ap.add_argument("--follow", "-f", type=int, metavar="SEC",
                    help="自动刷新间隔(秒)")
    args = ap.parse_args()

    show_status(job_filter=args.filter, remote_dir=args.remote_dir, follow=args.follow)


if __name__ == "__main__":
    main()
