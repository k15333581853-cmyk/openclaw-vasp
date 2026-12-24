#!/usr/bin/env python3
"""
vasp_go.py - 一键完成:CIF → 输入文件 → 上传 → 提交 → 实时监控

完整流程,最简操作。给一个 CIF,后面全自动。

用法:
  python3 vasp_go.py material.cif              # 完整:生成+上传+提交+监控
  python3 vasp_go.py material.cif --no-submit   # 只生成+上传,不提交
  python3 vasp_go.py material.cif --no-monitor # 完整流程但最后不监控
  python3 vasp_go.py material.cif --tail        # 只启动监控(任务已提交)

任务名(上传目录名)默认 = CIF 文件名
"""

import argparse
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from subprocess import DEVNULL

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))


SCRIPT_DIR = TOOLS_ROOT
PREPARE = TOOLS_ROOT / "stages" / "opt.py"
VASP_NEW = TOOLS_ROOT / "remote" / "vasp_new.py"
VASP_TAIL = TOOLS_ROOT / "remote" / "vasp_tail.py"
SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"

from core import project as project_module  # noqa: E402  (依赖上面的 sys.path)
from core import run as run_module  # noqa: E402

STAGE = "opt"
# stages/opt.py 用这个标记回报它分配到的 run 目录
RUNDIR_MARKER = "[RUNDIR]"


def ok(message):
    print(f"  ✓ {message}")


def warn(message):
    print(f"  ⚠ {message}")


def download_file(remote, local):
    result = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "download", remote, "--local", str(local)],
        timeout=600,
    )
    return result.returncode == 0 and local.exists()


def sanitize_for_project_id(name: str) -> str:
    """把任意文件名转换成 project_id 风格(复用 core.project.sanitize_project_id)。"""
    from core import project as project_module
    return project_module.sanitize_project_id(name)


def _archive_01_opt(remote_dir: str, run_dir: Path) -> None:
    """拉取 01_opt 关键文件(CONTCAR/OUTCAR/POTCAR)到本地归档目录。

    任务完成后调用,使本地 01_opt/run-xxx/{output,input}/ 立即有真实结果。
    """
    out_dir = run_dir / "output"
    in_dir = run_dir / "input"
    out_dir.mkdir(parents=True, exist_ok=True)
    in_dir.mkdir(parents=True, exist_ok=True)
    # 关键文件:output/ 放 CONTCAR/OUTCAR,input/ 放 POTCAR
    targets = [
        ("output", "CONTCAR", out_dir / "CONTCAR"),
        ("output", "OUTCAR", out_dir / "OUTCAR"),
        ("input", "POTCAR", in_dir / "POTCAR"),
    ]
    print("  正在从远端拉取关键文件...")
    for subdir, name, local in targets:
        if local.exists() and local.stat().st_size > 100:
            print(f"  - {name} 已存在 ({local.stat().st_size} bytes), 跳过")
            continue
        remote = f"{remote_dir}/{name}"
        if download_file(remote, local):
            ok(f"  {name} ({local.stat().st_size} bytes)")
        else:
            warn(f"  {name} 拉取失败(可能任务还在跑或文件尚未生成)")


def run_step(name, args, cwd=None, max_retries=2, retry_delay=5):
    """跑一步子进程,实时显示输出。

    - 后台线程读 stdout,主线程不被 SIGINT 卡住
    - 失败时自动重试(max_retries 次),应对 JumpServer 限流
    """
    last_output = ""
    for attempt in range(1, max_retries + 2):  # 1 + 重试
        if attempt > 1:
            print(f"\n  [重试 {attempt-1}/{max_retries}] 等待 {retry_delay} 秒后重试...")
            time.sleep(retry_delay)

        print(f"\n{'=' * 60}")
        if attempt > 1:
            print(f"  {name}  (第 {attempt} 次尝试)")
        else:
            print(f"  {name}")
        print(f"{'=' * 60}")
        cmd = [sys.executable, "-u", str(args[0])] + list(args[1:])

        proc = subprocess.Popen(
            cmd, cwd=cwd,
            stdin=DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,       # 文本模式,read(1) 返回 str
            bufsize=0,        # unbuffered
        )

        output_queue = queue.Queue()

        def reader():
            """读子进程输出,read(1) 一次一字符,不会卡在行缓冲。"""
            try:
                while True:
                    chunk = proc.stdout.read(1)  # 读 1 字符(str)
                    if not chunk:
                        break
                    output_queue.put(chunk)
            except Exception:
                pass
            output_queue.put(None)  # 结束标记

        t = threading.Thread(target=reader, daemon=True)
        t.start()

        output_chunks = []
        while True:
            try:
                chunk = output_queue.get(timeout=0.3)
            except queue.Empty:
                continue
            except KeyboardInterrupt:
                try:
                    proc.send_signal(signal.SIGINT)
                except (ProcessLookupError, OSError):
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=2)
                sys.exit("\n[中断] 用户按 Ctrl+C")
            if chunk is None:
                break
            sys.stdout.write(chunk)
            sys.stdout.flush()
            output_chunks.append(chunk)

        proc.wait()
        last_output = "".join(output_chunks)

        if proc.returncode == 0:
            return last_output

        # 失败,重试
        print(f"\n  ⚠ {name} 返回码 {proc.returncode} (尝试 {attempt}/{max_retries+1})")
        if attempt > max_retries:
            sys.exit(f"\n[错误] {name} 重试 {max_retries} 次仍失败,放弃")

    return last_output


def extract_job_id(output):
    """从 vasp_new.py 的输出里提取 Job ID。"""
    # 匹配: "Job ID = 8732" 或 "908732.sample01"
    m = re.search(r"Job ID\s*[=:]\s*(\d+)", output)
    if m:
        return m.group(1)
    m = re.search(r"(\d+)\.sample01", output)
    if m:
        return m.group(1)
    return None


def extract_run_dir(output):
    """从 stages/opt.py 的输出里取 [RUNDIR] 标记的 run 目录。"""
    found = None
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(RUNDIR_MARKER):
            found = line[len(RUNDIR_MARKER):].strip()
    return Path(found) if found else None


def run_monitor(interval, remote_dir=None):
    """运行 vasp_tail.py,Ctrl+C 干净退出,Ctrl+C 后可重新启动。

    remote_dir 显式传给 vasp_tail:分阶段布局下远端路径是
    <项目>/<阶段>/run-NNN,靠任务名猜不出来。
    stdin=DEVNULL 避免继承 vasp_go 的 stdin(防止残留字符干扰 vasp_tail)。
    """
    cmd = [sys.executable, str(VASP_TAIL), "--interval", str(interval)]
    if remote_dir:
        cmd.append(str(remote_dir))
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
        proc.wait()  # 阻塞,等子进程退出
    except KeyboardInterrupt:
        # 把 SIGINT 转发给子进程(vasp_tail.py)
        try:
            proc.send_signal(signal.SIGINT)
        except (ProcessLookupError, OSError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)


def is_safe_remote_run_dir(remote_dir):
    """只允许删除 <remote_base>/<项目>/<阶段>/run-NNN 这一层。

    规则文档:取消任务时只能清理对应的 run-xxx,不能删除整个项目目录。
    所以这里既要挡住 / 和 remote_base 本身,也要挡住项目目录和阶段目录。
    """
    path = PurePosixPath(str(remote_dir))
    base = PurePosixPath(project_module.DEFAULT_REMOTE_BASE)
    if not path.is_absolute() or ".." in path.parts:
        return False
    try:
        rel = path.relative_to(base)
    except ValueError:
        return False
    # 必须正好是 项目/阶段/run-NNN 三层
    if len(rel.parts) != 3:
        return False
    _project, stage, run_id = rel.parts
    return (stage in run_module.STAGE_DIRS.values()
            and run_module.RUN_RE.match(run_id) is not None)


def find_real_job_id(job_name: str) -> str | None:
    """通过 PBS 任务名(Jobname)查找真实的 Job ID。

    run.json 中写入的 job_id 经常是 vasp_new.py 解析错误的
    "01" 这种 server local id,而真实 PBS Job ID 是 909766.sample01
    这种带 server 后缀的格式。这里直接用 qstat + Jobname 找。
    """
    qstat = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec", "qstat -u YOUR_ACCOUNT 2>&1"],
        capture_output=True, text=True, timeout=30,
    )
    for line in qstat.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("Job ID"):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[0][0].isdigit() and parts[3] == job_name:
            return parts[0]
    return None


def cancel_job(job_id, remote_dir, run_dir=None, no_interaction=False, job_name=None):
    """在服务器上 qdel 任务,并询问是否删除对应的远端目录。

    job_id 可能是 run.json 里写错的值(如 "01"),所以优先用 job_name
    通过 qstat 找真实 PBS Job ID。
    """
    real_job_id = None
    if job_name:
        real_job_id = find_real_job_id(job_name)
        if real_job_id:
            if real_job_id.split(".", 1)[0] != str(job_id):
                print(
                    f"  ⚠ run.json 里的 job_id={job_id} 与 PBS 实际 Job ID={real_job_id} 不一致"
                )
                print(f"    使用真实 ID: {real_job_id}")
        else:
            print(f"  ⚠ 在 qstat 中找不到 Jobname={job_name} 的任务(可能已结束或被清理)")
            if job_id:
                print(f"    run.json 里记录的 job_id={job_id} 也不可信,放弃取消")
            return
    if not real_job_id:
        if not job_id:
            return
        real_job_id = str(job_id)

    print(f"\n  取消任务 {real_job_id} (Jobname={job_name or '?'})...")
    cmd = [
        sys.executable, str(SERVER_SYNC), "exec",
        f"qdel {shlex.quote(real_job_id)} 2>&1",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        print(f"  ⚠ 取消命令失败: {result.stderr.strip() or result.stdout.strip()}")
        return

    # PBS 删除作业可能有短暂延迟;命令回显中也含 job_id,不能用 grep 判定。
    confirmed = False
    for _ in range(30):
        check = subprocess.run(
            [
                sys.executable, str(SERVER_SYNC), "exec",
                f"qstat -f {shlex.quote(real_job_id)} 2>&1",
            ],
            capture_output=True, text=True, timeout=30,
        )
        if "job_state =" not in check.stdout:
            print(f"  ✓ 任务 {real_job_id} 已取消")
            confirmed = True
            break
        time.sleep(2)
    if not confirmed:
        print(f"  ⚠ 任务 {real_job_id} 仍在队列中,请稍后再查")
        return

    if no_interaction:
        answer = "n"
    else:
        try:
            answer = input(
                f"  是否删除该 run 的远端目录 {remote_dir}? [y/n] (默认 n): "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "n"
    if answer not in ("y", "yes"):
        print(f"  已保留远端任务目录: {remote_dir}")
        return

    if not is_safe_remote_run_dir(remote_dir):
        print(f"  ⚠ 拒绝删除不安全的路径: {remote_dir}")
        return
    remote_path = PurePosixPath(remote_dir)
    quoted_dir = shlex.quote(str(remote_path))
    delete = subprocess.run(
        [sys.executable, str(SERVER_SYNC), "exec", f"rm -rf -- {quoted_dir}"],
        capture_output=True, text=True, timeout=60,
    )
    if delete.returncode != 0:
        print(f"  ⚠ 删除失败: {delete.stderr.strip() or delete.stdout.strip()}")
        return

    verify = subprocess.run(
        [
            sys.executable,
            str(SERVER_SYNC),
            "exec",
            f"test -e {quoted_dir} && ls -ld -- {quoted_dir}",
        ],
        capture_output=True, text=True, timeout=30,
    )
    output_lines = verify.stdout.splitlines()
    if output_lines and output_lines[0].startswith("$ "):
        output_lines = output_lines[1:]
    if any(line.strip() for line in output_lines):
        print(f"  ⚠ 远端任务目录仍然存在: {remote_dir}")
    else:
        print(f"  ✓ 已删除远端任务目录: {remote_dir}")

    # 询问是否一并删除本地目录
    if run_dir and Path(run_dir).exists():
        if no_interaction:
            local_answer = "n"
        else:
            try:
                local_answer = input(
                    f"  是否删除该 run 的本地目录 {run_dir}? [y/n] (默认 n): "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                local_answer = "n"
        if local_answer in ("y", "yes"):
            try:
                shutil.rmtree(run_dir)
                print(f"  ✓ 已删除本地目录: {run_dir}")
            except OSError as exc:
                print(f"  ⚠ 删除本地目录失败: {exc}")
        else:
            print(f"  已保留本地目录: {run_dir}")


def legacy_main():
    ap = argparse.ArgumentParser(
        description="CIF → 输入文件 → 服务器 → 实时监控 一键完成",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 vasp_go.py material.cif              # 全自动
  python3 vasp_go.py Au.cif --no-submit       # 只生成输入文件
  python3 vasp_go.py Au.cif --tail            # 任务已提交,只启动监控
        """,
    )
    ap.add_argument("cif", help="输入 CIF 文件路径")
    ap.add_argument("--no-submit", action="store_true",
                    help="只生成输入文件 + 上传,不 qsub")
    ap.add_argument("--no-monitor", action="store_true",
                    help="完成后不启动实时监控")
    ap.add_argument("--tail", action="store_true",
                    help="只启动实时监控(任务已在服务器上跑)")
    ap.add_argument("--system", help="INCAR 的 SYSTEM 字段(默认 = CIF 文件名)")
    ap.add_argument("--project", "-p",
                    help="项目名(默认取 --system,再默认取 CIF 文件名);"
                         "对应 workspaces/<项目>/ 和服务器 <remote_base>/<项目>/")
    ap.add_argument("--run",
                    help="指定 run 编号如 run-002(默认自动取下一个,不覆盖旧 run)")
    ap.add_argument("--name", help="PBS 任务名(默认 <项目>-opt-NNN)")
    ap.add_argument("--no-vacuum", action="store_true",
                    help="不加真空层(2D 已画好的)")
    ap.add_argument("--interval", "-i", type=int, default=8,
                    help="监控轮询间隔(秒)")
    ap.add_argument("--fix-incar", action="store_true",
                    help="自动应用 P0/P1 修正(默认保留原版 INCAR)")
    ap.add_argument("--no-interaction", action="store_true",
                    help="跳过所有询问,直接走默认值(不启动监控、不删远端目录)")
    args = ap.parse_args()

    cif = Path(args.cif).expanduser().resolve()
    fallback_used = False
    if not cif.exists():
        # Fallback:从 00_cif_input/<项目名>.cif 找
        # 00_cif_input 位于 school-server-tools/workspaces/00_cif_input/
        cif_input_dir = (TOOLS_ROOT.parent.parent / "workspaces" / "00_cif_input").resolve()
        guessed_name = (
            args.project or sanitize_for_project_id(Path(args.cif).stem)
        )
        candidate = cif_input_dir / f"{guessed_name}.cif"
        rel_candidate = f"workspaces/00_cif_input/{guessed_name}.cif"
        if candidate.exists():
            print(f"  ⚠ {cif} 不存在,自动使用 00_cif_input/ 中的: {rel_candidate}")
            cif = candidate
            fallback_used = True
        else:
            cif_input_unresolved = TOOLS_ROOT.parent.parent / "workspaces" / "00_cif_input"
            available = (
                sorted(p.name for p in cif_input_unresolved.glob("*.cif"))
                if cif_input_unresolved.exists()
                else []
            )
            msg = [
                f"找不到 CIF: {cif}",
                "",
                f"  也尝试了: {rel_candidate}",
                "",
            ]
            if available:
                msg.append("  00_cif_input/ 中已有的 CIF:")
                for name in available:
                    msg.append(f"    {name}")
            else:
                msg.append("  00_cif_input/ 目录为空或不存在")
            msg.extend([
                "",
                "  解决方式(任选其一):",
                f"    1. cp <cif>  {rel_candidate}",
                f"    2. s_vasp_go {rel_candidate} --project <guessed_name>",
            ])
            sys.exit("\n".join(msg))

    # 模式 4: 只监控
    if args.tail:
        subprocess.run([sys.executable, str(VASP_TAIL), "--interval", str(args.interval)])
        return

    # 项目名自动修正:用户没传 --project 时,根据 CIF 元素找已有同名 workspace
    if not args.project:
        from core import project as project_module
        cif_counts = project_module.cif_element_counts(cif)
        guessed = project_module.sanitize_project_id(cif.stem)
        if cif_counts:
            match = project_module.find_existing_project_by_elements(
                cif_counts, exclude=guessed
            )
            if match and match != guessed:
                print(
                    f"  ⚠ CIF {cif.name} 元素 {cif_counts} 已经在项目 '{match}' 中,"
                    f"自动使用: --project {match}"
                )
                args.project = match
            elif cif.parent.name == "00_cif_input":
                # 来自 00_cif_input/<name>.cif, 用 stem 当 project_id
                print(
                    f"  ⚠ CIF 在 00_cif_input/,自动使用 --project {guessed}"
                )
                args.project = guessed
            else:
                # 没有更合适的项目,直接拒绝用 CIF 文件名新建项目
                print(
                    f"  ⚠ 不会用 CIF 文件名 '{guessed}' 命名新项目;"
                    f"请在 s_vasp_go 中显式使用 --project <项目名>。"
                )
                sys.exit(
                    f"请指定: s_vasp_go {cif} --project <项目名>"
                )

    # 步骤 1: 生成输入文件。
    # run 编号由 stages/opt.py 分配(自动取下一个),这里不能自己猜,
    # 所以让它把 run 目录用 [RUNDIR] 标记打出来,下面解析。
    prep_args = [PREPARE, str(cif)]
    if args.no_vacuum:
        prep_args.append("--no-vacuum")
    if args.system:
        prep_args.extend(["--system", args.system])
    if args.project:
        prep_args.extend(["--project", args.project])
    if args.run:
        prep_args.extend(["--run", args.run])
    if getattr(args, "fix_incar", False):
        # 强制自动应用(脚本/CI 用)
        prep_args.extend(["--no-interactive", "--yes"])
    # 默认:不传 --yes,让用户交互决定是否改 INCAR

    # run_step 用 CIF 所在目录做 cwd,这样 stages/opt.py 找 CIF 不会失败
    prep_output = run_step(
        "步骤 1/3: 生成输入文件 (CIF → POSCAR/INCAR/KPOINTS/POTCAR)",
        prep_args,
        cwd=str(cif.parent),
        max_retries=0,  # Input preparation allocates a run; do not allocate another on failure.
    )

    run_dir = extract_run_dir(prep_output)
    if run_dir is None:
        sys.exit("没能从 stages/opt.py 的输出里拿到 run 目录(缺少 [RUNDIR] 标记)")
    if not run_dir.is_dir():
        sys.exit(f"run 目录未生成: {run_dir}")

    manifest = run_module.read_manifest(run_dir)
    work_dir = run_module.input_dir(run_dir)
    remote_dir = manifest["remote_planned"]
    project_id = manifest["project_id"]
    run_id = manifest["run_id"]
    job_name = args.name or f"{project_id}-opt-{run_id.split('-')[-1]}"

    print(f"\n  项目/运行: {project_id} / {manifest['stage']} / {run_id}")
    print(f"  输入文件位置: {work_dir}")
    print(f"  远端目标: {remote_dir}")
    print(f"  PBS 任务名: {job_name}")
    print(f"  文件列表:")
    for f in sorted(work_dir.iterdir()):
        if f.is_file():
            print(f"    {f.name}  ({f.stat().st_size} bytes)")

    # 步骤 2: 上传 + 提交(只上传 input/,结果回收到同级 output/ 和 logs/)
    new_args = [VASP_NEW, str(work_dir), "--name", job_name,
                "--remote-path", remote_dir]
    if args.no_submit:
        new_args.append("--no-submit")

    submit_output = run_step("步骤 2/3: 上传 + 提交", new_args)

    # 提取 Job ID
    job_id = extract_job_id(submit_output) if not args.no_submit else None
    if job_id:
        print(f"\n  Job ID: {job_id}")

    # 回写 run.json:这个 run 的状态、job id、真实远端目录
    run_module.update_manifest(
        run_dir,
        status="submitted" if job_id else "uploaded",
        job_id=job_id,
        remote_directory=remote_dir,
        remote_name=job_name,
        timestamps={("submitted_at" if job_id else "uploaded_at"): run_module.now()},
    )

    # 步骤 3: 询问是否在当前终端启动监控
    if args.no_submit:
        print(f"\n  ✓ 输入文件已就位(未提交)")
        print(f"  服务器位置: {remote_dir}/")
        print(f"  手动提交: s_run 'cd {remote_dir} && qsub runvasp.pbs'")
        print(f"  本地 run: {run_dir}")
        return

    print(f"\n{'=' * 60}")
    print(f"  ✓ 任务已上服务器!")
    print(f"{'=' * 60}")
    print(f"  任务位置: {remote_dir}/")
    print(f"  本地 run: {run_dir}")
    if job_id:
        print(f"  Job ID: {job_id}")
    print()
    sys.stdout.flush()

    # 询问是否启动监控(无 TTY 或 --no-interaction 时直接走默认)
    if args.no_interaction:
        ans = "n"
    else:
        try:
            ans = input("  启动实时监控? [y/n] (默认 y): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = "n"

    if ans in ("", "y", "yes"):
        print()
        # 循环:让用户可以 Ctrl+C 后再选 Y 重新启动监控
        while True:
            try:
                run_monitor(args.interval, remote_dir)
            except KeyboardInterrupt:
                sys.stdout.write("\n")
                sys.stdout.flush()
                print("监控已停止")
                print()

            # 重新询问:继续监控 / 取消任务 / 退出
            if args.no_interaction:
                # --no-interaction 时默认直接退出,也不取消任务、不删目录
                break
            try:
                sys.stdout.write("  [m]再监控 [c]取消任务 [q]退出 (默认 m): ")
                sys.stdout.flush()
                ans2 = input().strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans2 = "q"

            if ans2 in ("c", "cancel"):
                if job_id:
                    cancel_job(job_id, remote_dir, run_dir=run_dir, no_interaction=args.no_interaction, job_name=job_name)
                    job_id = None
                else:
                    print("  (没有运行中的任务可取消)")
                try:
                    sys.stdout.write("  还要再监控吗? [y/n] (默认 n): ")
                    sys.stdout.flush()
                    ans3 = input().strip().lower()
                except (EOFError, KeyboardInterrupt):
                    ans3 = "n"
                if ans3 not in ("y", "yes"):
                    break
                print()
            elif ans2 in ("q", "quit", "exit"):
                if job_id:
                    try:
                        sys.stdout.write(f"  退出前取消任务 {job_id}? [y/n] (默认 n): ")
                        sys.stdout.flush()
                        ans4 = input().strip().lower()
                        if ans4 in ("y", "yes"):
                            cancel_job(job_id, remote_dir, run_dir=run_dir, no_interaction=args.no_interaction, job_name=job_name)
                    except (EOFError, KeyboardInterrupt):
                        pass
                break
            elif ans2 in ("n", "no"):
                if job_id:
                    try:
                        sys.stdout.write(f"  取消任务 {job_id}? [y/n] (默认 n): ")
                        sys.stdout.flush()
                        ans4 = input().strip().lower()
                        if ans4 in ("y", "yes"):
                            cancel_job(job_id, remote_dir, run_dir=run_dir, no_interaction=args.no_interaction, job_name=job_name)
                    except (EOFError, KeyboardInterrupt):
                        pass
                break
            print()
            print("(再次启动监控)")
    else:
        print()
        print(f"  已跳过监控。可以新开终端运行:")
        print(f"    s_vasp_tail {remote_dir}")
        if job_id:
            # 答 n 后仍问"退出前取消任务?"
            if args.no_interaction:
                ans4 = "n"
            else:
                try:
                    sys.stdout.write(
                        f"  退出前取消任务 {job_id}? [y/n] (默认 n): "
                    )
                    sys.stdout.flush()
                    ans4 = input().strip().lower()
                except (EOFError, KeyboardInterrupt):
                    ans4 = "n"
            if ans4 in ("y", "yes"):
                cancel_job(job_id, remote_dir, run_dir=run_dir, no_interaction=args.no_interaction, job_name=job_name)
            else:
                print(f"  注意:任务 {job_id} 还在服务器上跑")
                print(f"  手动取消: s_run 'qdel {job_id}'")

        # 答 n 跳过监控后:无条件自动下载 01_opt 关键文件(CONTCAR/OUTCAR/POTCAR)到本地
        if not args.no_submit:
            _archive_01_opt(remote_dir, run_dir)



def resolve_source_cif(value, project_id):
    """Accept an actual CIF path or an existing project's short name."""
    candidate=Path(value).expanduser().resolve()
    if candidate.is_file():return candidate
    if Path(value).suffix=='' and candidate.with_suffix('.cif').is_file():
        return candidate.with_suffix('.cif')
    if value==project_id and Path(value).name==value and not Path(value).suffix:
        from core import project
        root=project.local_project_root(project_id).resolve()
        data=project.load(project_id)
        source=(root/data.get('source_cif','00_source/'+project_id+'.cif')).resolve()
        if source.is_relative_to(root/'00_source') and source.is_file():return source
    raise FileNotFoundError('找不到源 CIF：'+str(candidate)+'；请提供 CIF 文件路径，或已有项目名（如 Pd）')


def main():
    # Existing explicit operation flags retain their behaviour; default invocation gets the two-level menu.
    if '--advanced' in sys.argv:
        original=sys.argv[:]
        try:
            sys.argv.remove('--advanced');return legacy_main()
        finally:sys.argv=original
    if any(flag in sys.argv for flag in ('--no-submit','--no-monitor','--tail','--no-interaction','--run','--name','--interval','-i')):
        return legacy_main()
    parser=argparse.ArgumentParser(description='01 OPT 主菜单，--advanced 使用原完整入口')
    parser.add_argument('cif');parser.add_argument('--project','-p');parser.add_argument('--system');parser.add_argument('--no-vacuum',action='store_true');parser.add_argument('--fix-incar',action='store_true')
    args=parser.parse_args()
    from cli.workflow_menu import menu
    pid=args.project or sanitize_for_project_id(args.system or Path(args.cif).stem)
    try:source=resolve_source_cif(args.cif,pid)
    except (OSError,ValueError) as exc:
        print(str(exc));return 1
    return menu(pid,'opt',legacy_main,{'cif':str(source),'no_vacuum':args.no_vacuum,'fix_incar':args.fix_incar,'system':args.system})


if __name__ == "__main__":
    main()
