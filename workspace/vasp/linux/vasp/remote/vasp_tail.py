#!/usr/bin/env python3
"""
vasp_tail.py - 实时显示服务器上 vasp.out 的新输出

类似 `tail -f vasp.out`,但跨堡垒机。每隔几秒拉一次,
只显示新增的行,带颜色/标记让迭代进度更直观。

用法:
  python3 vasp_tail.py                       # 默认监控 /public/home/YOUR_ACCOUNT/au-graphdiyne/
  python3 vasp_tail.py /path/to/job         # 指定目录
  python3 vasp_tail.py --interval 5         # 5 秒拉一次
  python3 vasp_tail.py --lines 30           # 初始显示末尾 30 行
"""

import argparse
import functools
import re
import subprocess
import sys
import time
from pathlib import Path


# 强制无缓冲输出(类似 python -u)
print = functools.partial(print, flush=True)


TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
DEFAULT_REMOTE = "/public/home/YOUR_ACCOUNT/au-graphdiyne"

# ANSI 颜色
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"


def run_remote(*args, timeout=15):
    cmd = ["python3", str(SERVER_SYNC), "exec"] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = r.stdout
        lines = out.splitlines()
        if lines and lines[0].startswith("$ "):
            lines = lines[1:]
        return "\n".join(lines)
    except subprocess.TimeoutExpired:
        return ""
    except Exception as e:
        return f"[error] {e}"


def strip_ansi(s):
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


def highlight(line):
    """给关键行上色"""
    s = strip_ansi(line)
    if "free  energy" in s and "TOTEN" in s:
        return GREEN
    if s.startswith("--------------------------------------- Iteration"):
        return BOLD + CYAN
    if "reached required accuracy" in s or "General timing" in s:
        return BOLD + GREEN
    if "forrtl:" in s or "ERROR" in s.upper():
        return RED
    if "WARNING" in s.upper():
        return YELLOW
    return ""


def get_job_state(remote_dir):
    """返回 (state, jobid)"""
    qstat = run_remote("qstat -u YOUR_ACCOUNT 2>&1")
    if not qstat.strip():
        return "queued", None
    jobid = None
    state = "queued"
    for line in qstat.splitlines():
        parts = line.split()
        if not parts or not parts[0][0].isdigit():
            continue
        if len(parts) >= 4:
            jobid = parts[0]
            if "R" in parts:
                state = "running"
            elif "Q" in parts:
                state = "queued"
            break
    return state, jobid


def check_completion(remote_dir):
    out = run_remote(f"cat {remote_dir}/vasp.out 2>&1", timeout=30)
    if "General timing and accounting" in out:
        return "finished"
    err = run_remote(f"tail -5 {remote_dir}/batch.err 2>&1")
    if "forrtl:" in strip_ansi(err):
        return "failed"
    return None


def autodetect_running_job():
    """自动检测用户正在跑的任务,返回 (jobname, full_remote_path)。"""
    qstat = run_remote("qstat -u YOUR_ACCOUNT 2>&1")
    if not qstat.strip():
        return None, None
    for line in qstat.splitlines():
        parts = line.split()
        if not parts or not parts[0][0].isdigit():
            continue
        # qstat 输出: JobID Username Queue Jobname SessID NDS TSK Memory Time S Time
        # 跳过表头
        if len(parts) < 4:
            continue
        try:
            job_id = parts[0]
            job_name = parts[3]
            # 检查远程目录是否存在
            candidate = f"/public/home/YOUR_ACCOUNT/{job_name}"
            check = run_remote(f"test -d {candidate} && echo OK", timeout=5)
            if "OK" in check:
                return job_name, candidate
        except (IndexError, ValueError):
            continue
    return None, None


def main():
    ap = argparse.ArgumentParser(description="VASP vasp.out 实时监控")
    ap.add_argument("remote_dir", nargs="?", default=None,
                    help=f"远程任务目录(默认自动检测正在跑的任务)")
    ap.add_argument("--interval", "-i", type=int, default=8,
                    help="轮询间隔(秒),默认 8")
    ap.add_argument("--lines", "-n", type=int, default=30,
                    help="初始显示末尾多少行")
    args = ap.parse_args()

    # 自动检测
    if args.remote_dir is None:
        detected_name, detected_dir = autodetect_running_job()
        if detected_dir:
            print(f"{CYAN}[自动检测]{RESET} 找到正在跑的任务: {BOLD}{detected_name}{RESET}")
            args.remote_dir = detected_dir
        else:
            args.remote_dir = DEFAULT_REMOTE
            print(f"{YELLOW}[未找到运行中的任务]{RESET} 使用默认: {DEFAULT_REMOTE}")

    remote = args.remote_dir
    name = Path(remote).name

    print(f"\n{BOLD}{'=' * 60}")
    print(f"  实时监控:{name}")
    print(f"  远程目录:{remote}")
    print(f"  轮询间隔:{args.interval} 秒")
    print(f"  按 Ctrl+C 停止")
    print(f"{'=' * 60}{RESET}\n")

    # 用 wc -l 获取总行数(更可靠)
    def get_total_lines():
        out = run_remote(f"wc -l < {remote}/vasp.out 2>&1").strip()
        try:
            return int(out.split()[0]) if out else 0
        except (ValueError, IndexError):
            return 0

    total_lines = get_total_lines()

    # 初始:读末尾 N 行作为基线
    initial = run_remote(f"tail -n {args.lines} {remote}/vasp.out 2>&1")
    if not initial.strip():
        print(f"{YELLOW}[等待]{remote}/vasp.out 生成...{RESET}")
        shown_lines = 0
    else:
        shown_lines = len(initial.splitlines())
        total_at_start = total_lines
        # 如果初始 tail 看到的行数 < total,说明有部分没显示
        # 这种情况下只显示尾部 N 行作 preview,后续从 N 开始
        if total_lines > shown_lines:
            shown_lines = total_lines - shown_lines
        print(f"{CYAN}=== 初始末尾 {min(args.lines, total_lines)} 行 (总 {total_lines} 行) ==={RESET}")
        for line in initial.splitlines():
            color = highlight(line)
            if color:
                print(f"{color}{line}{RESET}")
            else:
                print(line)
        print(f"{CYAN}=== 后续实时输出 ==={RESET}")

    try:
        while True:
            time.sleep(args.interval)

            completion = check_completion(remote)

            if completion == "finished":
                # 拉完整体,显示所有未显示的行
                final = run_remote(f"cat {remote}/vasp.out 2>&1", timeout=30)
                final_lines = final.splitlines()
                new_lines = final_lines[shown_lines:]
                for line in new_lines:
                    color = highlight(line)
                    if color:
                        print(f"{color}{line}{RESET}")
                    else:
                        print(line)
                state, jobid = get_job_state(remote)
                print(f"\n{BOLD}{GREEN}✓ 任务已完成!{RESET}")
                if jobid:
                    print(f"  Job ID: {jobid}")
                break

            if completion == "failed":
                err = run_remote(f"tail -n 30 {remote}/batch.err")
                print(f"\n{RED}{BOLD}✗ 任务失败!{RESET}")
                print(f"  batch.err 末尾:\n{err}")
                break

            # 拿总行数
            new_total = get_total_lines()
            if new_total <= 0:
                continue
            if new_total > total_lines:
                # 计算新增的行:从 total_lines + 1 开始,取 (new_total - total_lines) 行
                start_line = total_lines + 1
                count = new_total - total_lines
                # 用 sed 取特定行范围
                content = run_remote(
                    f"sed -n '{start_line},{new_total}p' {remote}/vasp.out"
                )
                for line in content.splitlines():
                    color = highlight(line)
                    if color:
                        print(f"{color}{line}{RESET}")
                    else:
                        print(line)
                total_lines = new_total
            elif new_total < total_lines:
                # 文件被截断了(罕见),重置基线
                total_lines = new_total

    except KeyboardInterrupt:
        print(f"\n{YELLOW}停止监控{RESET}")


if __name__ == "__main__":
    main()
