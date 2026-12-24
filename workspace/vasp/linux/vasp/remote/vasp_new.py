#!/usr/bin/env python3
"""
vasp_new.py - 一键:VASP 输入文件 → 上传服务器 → qsub 提交 → 返回 jobid

流程:
  1. 读取/确认 SYSTEM 名(从 INCAR 或目录名)
  2. 修改 PBS 脚本的 -N 任务名
  3. 上传到 /public/home/YOUR_ACCOUNT/<任务名>/
  4. qsub 提交
  5. 解析并返回 jobid

用法:
  python3 vasp_new.py                    # 在当前目录运行
  python3 vasp_new.py my_calc            # 指定任务目录
  python3 vasp_new.py my_calc --name newname  # 指定任务名
  python3 vasp_new.py --dry-run          # 仅显示,不实际提交
  python3 vasp_new.py --remote-dir /path  # 自定义远程目录
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parent.parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
SERVER_SYNC = TOOLS_ROOT.parent / "server_sync.py"
DEFAULT_REMOTE_BASE = "/public/home/YOUR_ACCOUNT"

if not SERVER_SYNC.exists():
    print(f"错误:找不到 {SERVER_SYNC}")
    sys.exit(1)


def header(t):
    print()
    print("=" * 60)
    print(f"  {t}")
    print("=" * 60)


def read_system(incar_path):
    """从 INCAR 读 SYSTEM 字段。"""
    if not incar_path.exists():
        return None
    with open(incar_path) as f:
        for line in f:
            line = line.split("#")[0].strip()
            if line.upper().startswith("SYSTEM") and "=" in line:
                return line.split("=", 1)[1].strip()
    return None


def update_pbs_n(pbs_path, job_name):
    """更新 PBS 脚本中的 -N 任务名。"""
    if not pbs_path.exists():
        print(f"  ✗ 找不到 PBS 脚本: {pbs_path}")
        return False
    content = pbs_path.read_text()
    if not re.search(r"#PBS\s+-N\s+\S+", content):
        print(f"  ⚠ PBS 中没找到 -N,跳过修改")
        return False
    new_content = re.sub(r"#PBS\s+-N\s+\S+", f"#PBS -N {job_name}", content)
    if new_content == content:
        print(f"  ✓ PBS -N 已是: {job_name}")
    else:
        pbs_path.write_text(new_content)
        print(f"  ✓ PBS -N 改为: {job_name}")
    return True


def run_server_sync(*args, capture=True, timeout=120):
    """调用 server_sync.py 子命令(带 timeout 防止无限挂起)。"""
    import os
    # 环境变量 VASP_NEW_TIMEOUT 覆盖默认 120s
    timeout = int(os.environ.get("VASP_NEW_TIMEOUT", timeout))
    cmd = ["python3", str(SERVER_SYNC)] + list(args)
    try:
        result = subprocess.run(cmd, capture_output=capture, text=True, timeout=timeout)
        return result
    except subprocess.TimeoutExpired:
        # 返回一个假的 result,返回码 124 (类似 GNU timeout 工具)
        class FakeResult:
            stdout = ""
            stderr = f"[超时] 命令超过 {timeout} 秒未响应"
            returncode = 124
        return FakeResult()


def parse_qstat_id(output):
    """从 qsub 输出解析 job ID。

    qsub 输出通常是:
      902345.sample01
    或仅:
      12345
    """
    m = re.search(r"(\d+)(?:\.[\w.-]+)?", output)
    if m:
        return m.group(1)
    return None


def main():
    ap = argparse.ArgumentParser(description="VASP 任务一键上传提交")
    ap.add_argument("job_dir", nargs="?", default=".",
                    help="本地任务目录(默认当前)")
    ap.add_argument("--name", help="任务名(默认用 SYSTEM 或目录名)")
    ap.add_argument("--remote-dir", help="远程基础目录(默认 /public/home/YOUR_ACCOUNT)")
    ap.add_argument("--remote-path",
                    help="完整远程目录(如 /public/home/YOUR_ACCOUNT/<项目>/01_opt/run-001);"
                         "给定后不再用 基础目录+任务名 拼接")
    ap.add_argument("--dry-run", action="store_true",
                    help="只显示要做什么,不实际执行")
    ap.add_argument("--no-upload", action="store_true",
                    help="跳过上传(假设已上传)")
    ap.add_argument("--no-submit", action="store_true",
                    help="只上传,不提交")
    ap.add_argument("--ssh-no-interactive", action="store_true",
                    help="禁用 server_sync 的交互提示")
    args = ap.parse_args()

    job_dir = Path(args.job_dir).resolve()
    if not job_dir.is_dir():
        sys.exit(f"不是目录: {job_dir}")

    # Managed runs must use the same stop fence and reconciled submission path.
    sys.path.insert(0,str(TOOLS_ROOT.parent))
    from core import project as project_module,run as run_module,task_control
    managed=job_dir.parent if job_dir.name=='input' else job_dir
    if run_module.manifest_path(managed).is_file() and not args.dry_run and not args.no_submit:
        from remote.workflow_jobs import submit
        metadata=run_module.read_manifest(managed)
        task_control.require_run_enabled(managed)
        remote=metadata.get('remote_directory') or metadata.get('remote_planned')
        if not remote or (args.remote_path and args.remote_path.rstrip('/')!=remote):
            raise ValueError('远端路径必须与 run 记录一致')
        result=submit(managed,remote,input_dir=job_dir)
        print('Job ID = '+result['job_id'])
        return
    if (not args.dry_run and not args.no_submit and
            job_dir.is_relative_to(project_module.WORKSPACES_ROOT.resolve())):
        raise ValueError('工作区中的计算必须有 run 元数据，并通过受保护提交入口执行')
    os.chdir(job_dir)

    # 1. 确定任务名
    header("步骤 1/4: 确定任务名")
    incar = job_dir / "INCAR"
    pbs = job_dir / "runvasp.pbs"

    job_name = args.name or read_system(incar) or job_dir.name
    job_name = re.sub(r"[^\w\-]", "_", job_name)
    print(f"  任务名: {job_name}")
    if not read_system(incar) and not args.name:
        print(f"  (从目录名 {job_dir.name} 推断)")

    # 2. 检查必要文件
    header("步骤 2/4: 检查输入文件")
    required = ["POSCAR", "INCAR", "KPOINTS", "POTCAR", "runvasp.pbs"]
    missing = [f for f in required if not (job_dir / f).exists()]
    if missing:
        print(f"  ✗ 缺少文件: {', '.join(missing)}")
        print(f"  请先用 s_vasp_prep (stages/opt.py) 生成")
        sys.exit(1)
    for f in required:
        size = (job_dir / f).stat().st_size
        print(f"  ✓ {f}  ({size} bytes)")

    # 3. 更新 PBS -N
    header("步骤 3/4: 更新 PBS 任务名")
    if not args.dry_run:
        update_pbs_n(pbs, job_name)
    else:
        print(f"  [dry-run] 将 -N 改为 {job_name}")

    # 4. 上传 + 提交
    if args.remote_path:
        # 分阶段布局:远端路径是 <项目>/<阶段>/run-NNN,和 PBS 任务名无关
        remote_path = args.remote_path.rstrip("/")
    else:
        remote_base = args.remote_dir or DEFAULT_REMOTE_BASE
        remote_path = f"{remote_base.rstrip('/')}/{job_name}"

    header("步骤 4/4: 上传 + 提交")
    print(f"  本地: {job_dir}")
    print(f"  远程: {remote_path}")

    if args.dry_run:
        print(f"\n  [dry-run] 将执行:")
        print(f"    1. python3 server_sync.py upload {job_dir} --remote {remote_path}")
        print(f"    2. python3 server_sync.py exec 'cd {remote_path} && qsub runvasp.pbs'")
        return

    # 上传
    jobid = None
    if not args.no_upload:
        print(f"\n  → 上传中...")
        result = run_server_sync(
            "upload", str(job_dir), "--remote", remote_path, capture=False
        )
        if result.returncode != 0:
            print(f"  ✗ 上传失败")
            if result.stderr:
                print(result.stderr)
            sys.exit(1)
        print(f"  ✓ 上传完成")

    # 提交
    if not args.no_submit:
        print(f"\n  → 提交作业...")
        qsub_cmd = f"cd {remote_path} && qsub runvasp.pbs"
        result = run_server_sync("exec", qsub_cmd)
        print(f"  {result.stdout}")
        if result.returncode != 0:
            print(f"  ✗ 提交失败")
            if result.stderr:
                print(result.stderr)
            sys.exit(1)

        jobid = parse_qstat_id(result.stdout)
        if jobid:
            print(f"\n  ✓ 提交成功!Job ID = {jobid}")
        else:
            print(f"\n  ✓ 提交完成(无法解析 job ID)")

    # 总结
    print()
    print("=" * 60)
    print(f"  任务: {job_name}")
    if jobid:
        print(f"  Job ID: {jobid}")
    print(f"  远程路径: {remote_path}")
    print()
    print("  后续:")
    print(f"    看状态: s_vasp_status {jobid or job_name}")
    print(f"    下载结果: s_vasp_pull {job_name}")
    print(f"    直接 SSH 进去看:")
    print(f"      s_run 'cd {remote_path} && ls && tail OUTCAR'")
    print("=" * 60)


if __name__ == "__main__":
    main()
