#!/usr/bin/env python3
"""
vasp_watch.py - VASP 任务完成监控 + 桌面通知

检测任务完成或失败的条件:
  ✓ 完成: vasp.out 包含 "General timing and accounting"
  ✓ 完成: CONTCAR 长时间不变 + 无活动
  ✗ 失败: batch.err 包含 "forrtl:" 致命错误
  ⚠ 卡住: 文件 N 分钟没变

用法:
  python3 vasp_watch.py                     # 监控默认任务 au-graphdiyne
  python3 vasp_watch.py my_calc             # 监控指定任务
  python3 vasp_watch.py --interval 60        # 每 60 秒检查一次
  python3 vasp_watch.py --timeout 600       # 600 分钟无活动则报警
  python3 vasp_watch.py --once              # 只检查一次,不循环
"""

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
DEFAULT_REMOTE_BASE = "/public/home/YOUR_ACCOUNT"
LOG_FILE = Path.home() / ".vasp_watch.log"


def run_server(*args, timeout=30):
    """调用 server_sync.py exec"""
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


def notify(title, body, urgency="normal"):
    """发桌面通知。"""
    try:
        subprocess.run(
            ["notify-send", "-u", urgency, "-t", "0", "-c", "VASP", title, body],
            timeout=5,
        )
        print(f"[通知] {title}: {body}")
    except Exception as e:
        # 退化为终端打印
        print(f"\n{'=' * 60}")
        print(f"  {title}")
        print(f"  {body}")
        print(f"{'=' * 60}\n")
        # 还试一下 beep
        try:
            subprocess.run(["paplay", "/usr/share/sounds/freedesktop/stereo/complete.oga"],
                          timeout=2)
        except Exception:
            try:
                print("\a", end="", flush=True)
            except Exception:
                pass


def log_msg(msg):
    """写日志"""
    try:
        with open(LOG_FILE, "a") as f:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def get_remote_state(remote_dir):
    """获取远程任务状态。返回 dict。"""
    state = {
        "running": False,
        "finished": False,
        "failed": False,
        "stuck": False,
        "ion_steps": 0,
        "free_energies": [],
        "last_file_change": None,
        "files": {},
        "error_msg": None,
    }

    # 1. 看 vasp.out
    vasp_out = run_server(f"tail -50 {remote_dir}/vasp.out 2>&1")
    if not vasp_out.strip():
        state["error_msg"] = "无法读取 vasp.out"
        return state

    # 2. 完成检测
    full_out = run_server(f"cat {remote_dir}/vasp.out 2>&1")
    if "General timing and accounting" in full_out:
        state["finished"] = True
        state["running"] = False
    else:
        # 检查失败:batch.err 里最近的时间戳要在 vasp.out 最后写入时间之后
        # (旧任务的 forrtl 错误会保留,需要看时间戳判断)
        out_mtime = run_server(f"stat -c '%Y' {remote_dir}/vasp.out 2>&1").strip()
        err_mtime = run_server(f"stat -c '%Y' {remote_dir}/batch.err 2>&1").strip()
        out_size = run_server(f"stat -c '%s' {remote_dir}/vasp.out 2>&1").strip()
        try:
            if (int(err_mtime) < int(out_mtime) and
                    int(out_size) > 1000):
                # vasp.out 在 batch.err 之后还有更新,且有内容 → 在跑
                state["running"] = True
            else:
                # 检查是否有 forrtl 错误
                err_recent = run_server(
                    f"tail -200 {remote_dir}/batch.err 2>&1").strip()
                if "forrtl:" in err_recent:
                    state["failed"] = True
                    state["error_msg"] = "VASP 崩溃 (forrtl error)"
                else:
                    state["running"] = True
        except ValueError:
            state["running"] = True

    # 3. 离子步数
    outcar = run_server(f"grep -c 'Iteration' {remote_dir}/OUTCAR 2>&1").strip()
    try:
        state["ion_steps"] = int(outcar.split("\n")[-1])
    except (ValueError, IndexError):
        pass

    # 4. 最近能量
    free_e = run_server(f"grep 'free  energy' {remote_dir}/OUTCAR 2>&1").strip()
    if free_e:
        lines = free_e.splitlines()
        state["free_energies"] = lines[-3:]  # 最近 3 行

    # 5. 文件状态
    ls_out = run_server(f"ls -la --time-style=+%s {remote_dir}/ 2>&1").strip()
    if ls_out:
        for line in ls_out.splitlines():
            parts = line.split()
            if len(parts) >= 7 and not line.startswith("total"):
                fname = parts[-1]
                mtime = parts[5]
                try:
                    state["files"][fname] = int(mtime)
                except ValueError:
                    pass

    # 6. 最新文件修改时间
    if state["files"]:
        state["last_file_change"] = max(state["files"].values())

    return state


def format_progress(state, name):
    """格式化进度信息。"""
    lines = []
    lines.append(f"  任务: {name}")
    lines.append(f"  状态: {'完成 ✓' if state['finished'] else '失败 ✗' if state['failed'] else '运行中...' if state['running'] else '未知'}")
    lines.append(f"  离子步: {state['ion_steps']} / 120")
    if state["free_energies"]:
        lines.append(f"  最近能量:")
        for e in state["free_energies"][-3:]:
            lines.append(f"    {e.strip()}")
    if state["error_msg"]:
        lines.append(f"  错误: {state['error_msg']}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="VASP 任务完成监控")
    ap.add_argument("name", nargs="?", default="au-graphdiyne",
                    help="任务名(对应 /public/home/YOUR_ACCOUNT/<name>/)")
    ap.add_argument("--interval", "-i", type=int, default=60,
                    help="检查间隔(秒),默认 60")
    ap.add_argument("--timeout", "-t", type=int, default=30,
                    help="无活动超时(分钟),默认 30")
    ap.add_argument("--once", action="store_true",
                    help="只检查一次,不循环")
    ap.add_argument("--remote-dir", help="自定义远程目录")
    ap.add_argument("--no-notify", action="store_true",
                    help="禁用桌面通知")
    args = ap.parse_args()

    remote_dir = args.remote_dir or f"{DEFAULT_REMOTE_BASE}/{args.name}"
    name = Path(remote_dir).name
    log_msg(f"开始监控 {remote_dir}")

    last_change = None
    stuck_notified = False

    print(f"开始监控任务: {name}")
    print(f"远程目录: {remote_dir}")
    print(f"检查间隔: {args.interval} 秒")
    print(f"按 Ctrl+C 停止\n")

    iteration = 0
    while True:
        iteration += 1
        state = get_remote_state(remote_dir)
        ts = datetime.now().strftime("%H:%M:%S")

        print(f"[{ts}] #{iteration}")
        print(format_progress(state, name))
        print()

        log_msg(f"检查 #{iteration}: ion_steps={state['ion_steps']}, "
                f"running={state['running']}, finished={state['finished']}")

        # 完成 / 失败 / 卡住 → 通知
        if state["finished"]:
            if not args.no_notify:
                notify(
                    f"VASP 完成: {name}",
                    f"离子步:{state['ion_steps']}\n最新能量:{state['free_energies'][-1].strip() if state['free_energies'] else 'N/A'}",
                    urgency="normal"
                )
            print(f"  ✓ 任务完成!")
            log_msg(f"完成")
            break

        if state["failed"]:
            if not args.no_notify:
                notify(
                    f"VASP 失败: {name}",
                    state["error_msg"] or "未知错误",
                    urgency="critical"
                )
            print(f"  ✗ 任务失败: {state['error_msg']}")
            log_msg(f"失败: {state['error_msg']}")
            break

        # 检测卡住(文件长时间不变)
        if state["last_file_change"] and last_change == state["last_file_change"]:
            # 距离上次"文件变化"超过 timeout 分钟
            if last_change and (time.time() - last_change) > args.timeout * 60:
                if not stuck_notified and not args.no_notify:
                    notify(
                        f"VASP 可能卡住: {name}",
                        f"文件已 {args.timeout} 分钟未变",
                        urgency="low"
                    )
                    stuck_notified = True
                print(f"  ⚠ 文件已 {args.timeout} 分钟未变")
        else:
            if last_change is not None:
                print(f"  → 文件有更新(活跃中)")
            last_change = state["last_file_change"]
            stuck_notified = False

        if args.once:
            break

        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n停止监控")
