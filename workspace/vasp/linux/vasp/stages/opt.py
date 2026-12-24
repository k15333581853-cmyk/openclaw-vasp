#!/usr/bin/env python3
"""
stages/opt.py - VASP 结构优化(opt)阶段的计算准备主入口

完整流程:
  1. CIF → POSCAR(自动 2D 检测 + 真空层)
  2. 复制 INCAR/KPOINTS 模板
  3. 生成 POTCAR
  4. 参数分析与报告
  5. 交互式确认修改

用法(别名 s_vasp_prep):
  python3 stages/opt.py material.cif
  python3 stages/opt.py material.cif --project Au-graphdiyne
  python3 stages/opt.py material.cif --no-vacuum
  python3 stages/opt.py --analyze-only  # 只分析,不改文件

默认输出到 workspaces/<项目>/01_opt/run-NNN/input/,每跑一次新建一个 run。
"""

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
TEMPLATES_DIR = SCRIPT_DIR / "templates"
POTCAR_DIR = SCRIPT_DIR / "core" / "potcar"
# templates/ 下按阶段分目录:跨阶段公用的放 common/,opt 阶段专用的放 opt/
PBS_TEMPLATE = "common/runvasp.pbs"
VDW_KERNEL_TEMPLATE = "opt/vdw_kernel.bindat"

from core import project as project_module  # noqa: E402  (依赖上面的 sys.path)
from core import run as run_module  # noqa: E402

STAGE = "opt"
# 给 vasp_go.py 解析用的机器可读标记:run 编号是这里分配的,上层不能自己猜
RUNDIR_MARKER = "[RUNDIR]"


def header(title):
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)


def setup_workdir(args, cif_path):
    """确定并切换到工作目录,返回 (workdir, ctx)。

    默认(符合 VASP目录存放规则.txt):
        workspaces/<项目>/01_opt/run-NNN/input/
        每跑一次分配一个新 run,不覆盖旧结果;ctx 带项目/run 信息
    --in-place:   在当前目录操作,ctx 为 None
    --output-dir: 自定义输出目录,ctx 为 None
    """
    if args.in_place:
        print(f"  工作目录: {Path.cwd()} (--in-place)")
        return Path.cwd(), None

    if args.output_dir:
        workdir = Path(args.output_dir).expanduser().resolve()
        workdir.mkdir(parents=True, exist_ok=True)
        os.chdir(workdir)
        print(f"  工作目录: {workdir} (--output-dir)")
        return workdir, None

    # 默认:落到 workspaces 的项目/阶段/run 结构里
    project_id = project_module.sanitize_project_id(
        args.project or args.system or cif_path.stem
    )
    cif_counts = project_module.cif_element_counts(cif_path)
    if not args.project and cif_counts:
        match = project_module.find_existing_project_by_elements(
            cif_counts, exclude=project_id
        )
        if match and match != project_id:
            print(
                f"  ⚠ {cif_path.name} 的元素 {cif_counts} 已经属于项目 '{match}',"
                f"而不是自动推断的 '{project_id}'。"
            )
            print(
                f"  → 使用: s_vasp_go <CIF> --project {match}"
            )
            project_id = match
    try:
        project_root, project_data = project_module.ensure_project(
            project_id, source_cif=cif_path
        )
    except FileExistsError as e:
        sys.exit(str(e))
    run_id, run_dir = run_module.create_run(project_root, STAGE, args.run)
    workdir = run_module.input_dir(run_dir)
    os.chdir(workdir)

    remote_dir = run_module.remote_run_path(
        project_data["remote_root"], STAGE, run_id
    )
    print(f"  项目: {project_id}")
    print(f"  阶段: {run_module.stage_dir_name(STAGE)}   运行: {run_id}")
    print(f"  工作目录: {workdir}")
    print(f"  远端对应: {remote_dir}")

    return workdir, {
        "project_id": project_id,
        "project_root": project_root,
        "project_data": project_data,
        "run_id": run_id,
        "run_dir": run_dir,
        "remote_dir": remote_dir,
    }


def copy_model_poscar(source, expected_sha256, target):
    """Preserve a selected model's cell, sites, atom order and constraints exactly."""
    content = Path(source).read_bytes()
    import hashlib
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError('模型 POSCAR 已变化，不准备计算')
    from ase.io import read
    import io
    if not len(read(io.StringIO(content.decode()), format='vasp')):
        raise ValueError('模型 POSCAR 没有原子')
    Path(target).write_bytes(content)


def step_cif_to_poscar(cif_path, args):
    """步骤 1: CIF → POSCAR"""
    header("步骤 1/5: CIF → POSCAR")
    from core.cif2poscar import detect_2d, add_vacuum, write_poscar

    try:
        from ase.io import read
        import numpy as np
    except ImportError:
        sys.exit("缺少 ase,先安装: pip install ase")

    atoms = read(str(cif_path))
    is_2d, current_vacuum = detect_2d(atoms)

    cell = atoms.get_cell()
    print(f"  元素: {' '.join(sorted(set(atoms.get_chemical_symbols())))}")
    print(f"  a={np.linalg.norm(cell[0]):.3f}  b={np.linalg.norm(cell[1]):.3f}  "
          f"c={np.linalg.norm(cell[2]):.3f} Å")
    print(f"  2D: {'是' if is_2d else '否'} (真空 ≈ {current_vacuum:.1f} Å)")

    if args.force_vacuum and is_2d:
        atoms = add_vacuum(atoms, args.vacuum)
        new_c = float(np.linalg.norm(atoms.get_cell()[2]))
        print(f"  [强制] 加真空: 新 c = {new_c:.3f} Å")
    elif args.no_vacuum:
        print(f"  真空: --no-vacuum 跳过")
    elif is_2d and current_vacuum < 5.0:
        atoms = add_vacuum(atoms, args.vacuum)
        new_c = float(np.linalg.norm(atoms.get_cell()[2]))
        print(f"  加真空(原仅 {current_vacuum:.1f} Å): 新 c = {new_c:.3f} Å")
    else:
        print(f"  真空: 已检测到 {current_vacuum:.1f} Å,尊重建模,不修改")

    poscar_path = Path(args.poscar)
    write_poscar(atoms, str(poscar_path))
    print(f"  ✓ {poscar_path}")
    return poscar_path


def step_copy_templates(args):
    """步骤 2: 复制 INCAR/KPOINTS/PBS/vdw_kernel 模板,并替换 SYSTEM"""
    header("步骤 2/5: 复制模板(INCAR/KPOINTS/PBS)")
    # 注意:vdw_kernel.bindat 必须复制(DFT-D3 需要),即使文件已存在也覆盖(防止旧的)
    # 文件名根据 PBS 脚本里实际调用的决定;用户改了 PBS 名字时,vdw 文件也要跟着改
    items = [
        ("INCAR", args.incar_template),
        ("KPOINTS", args.kpoints_template),
        ("runvasp.pbs", PBS_TEMPLATE),
    ]
    # vdw_kernel.bindat 作为可选附加项
    if (TEMPLATES_DIR / VDW_KERNEL_TEMPLATE).exists():
        items.append(("vdw_kernel.bindat", VDW_KERNEL_TEMPLATE))

    for name, src_name in items:
        src = TEMPLATES_DIR / src_name
        dst = Path(name)
        if not src.exists():
            # 任何模板缺失都要出声:静默跳过会让 runvasp.pbs 悄悄漏掉,
            # 一直到上传提交才暴露
            print(f"  ⚠ 模板不存在: {src}")
            continue
        # vdw_kernel.bindat 总是强制覆盖(它不常变,但要保证最新)
        force = args.force or (name == "vdw_kernel.bindat")
        if dst.exists() and not force:
            print(f"  ⊙ {dst} 已存在,跳过(用 --force 覆盖)")
        else:
            shutil.copy2(src, dst)
            print(f"  ✓ {dst} (来自 {src.name})")

    # 替换 SYSTEM 行
    if args.system and Path("INCAR").exists():
        replace_system_in_incar(args.system)
    elif not args.system:
        print()
        print("  💡 提示: 用 --system '<名字>' 可自动设置 SYSTEM 字段")
        print("     当前 INCAR 的 SYSTEM = 模板里的旧名字,记得改")


def replace_system_in_incar(system_name):
    """替换 INCAR 中的 SYSTEM 行。"""
    incar_path = Path("INCAR")
    with open(incar_path) as f:
        lines = f.readlines()

    replaced = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if not replaced and stripped.upper().startswith("SYSTEM"):
            new_lines.append(f"SYSTEM = {system_name}\n")
            replaced = True
        else:
            new_lines.append(line)

    if replaced:
        with open(incar_path, "w") as f:
            f.writelines(new_lines)
        print(f"  ✓ 已设置 SYSTEM = {system_name}")
    else:
        # INCAR 里没有 SYSTEM 行,追加
        with open(incar_path, "w") as f:
            f.writelines(lines)
            f.write(f"\nSYSTEM = {system_name}\n")
        print(f"  ✓ 已追加 SYSTEM = {system_name}")


def step_gen_potcar(args, ctx=None):
    """步骤 3: 生成 POTCAR(顺序严格匹配 POSCAR)"""
    header("步骤 3/5: 生成 POTCAR")
    poscar_path = args.poscar if Path(args.poscar).is_absolute() else Path.cwd() / args.poscar
    import subprocess
    cmd = [sys.executable, "-u", str(POTCAR_DIR / "gen_potcar.py"), str(poscar_path)]
    if args.no_ssh:
        cmd.append("--no-ssh")
    if args.potcar_dir:
        cmd.extend(["--potcar-dir", args.potcar_dir])

    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout, end="")
    if ctx is not None:
        log=run_module.log_dir(ctx["run_dir"])/"potcar-generation.log"
        log.parent.mkdir(parents=True,exist_ok=True)
        log.write_text(result.stdout+result.stderr)
    if result.returncode != 0:
        print(f"  ✗ POTCAR 生成失败")
        if result.stderr:
            print(result.stderr)
        return False
    return True


def step_analyze(args, ctx=None):
    """步骤 4: 参数分析"""
    header("步骤 4/5: 参数分析")
    from core.analyzer import analyze, format_report

    if ctx is not None:
        system_name = (f"{ctx['project_id']} / "
                       f"{run_module.stage_dir_name(STAGE)} / {ctx['run_id']}")
    else:
        # 工作目录就是输出目录,用它的名字;--analyze-only 时也走这条
        system_name = args.system or Path(args.poscar).resolve().parent.name or "未命名"
    potcar_path = "POTCAR" if Path("POTCAR").exists() else None
    issues, info = analyze("INCAR", "KPOINTS", args.poscar, potcar_path)

    print(format_report(issues, info, system_name=system_name))
    return issues


def apply_fixes(issues, auto=False):
    """根据 issues 应用修改到 INCAR。

    auto=True:  自动应用所有 P0/P1(跳过 P2)
    auto=False: 交互模式
      - Y: 全部应用 P0/P1
      - n: 全部不应用
      - s: 逐项选择
    非交互(无 tty): 静默跳过
    """
    if not issues:
        return

    # 决定要应用哪些 issues
    if auto:
        skipped = sum(1 for lvl, *_ in issues if lvl == "P2")
        to_apply = [i for i in issues if i[0] in ("P0", "P1")]
        print(f"\n[自动] 应用 P0/P1 建议 (跳过 {skipped} 条 P2 建议)")
        if not to_apply:
            print("  没有 P0/P1 建议可应用")
            return
    elif not sys.stdin.isatty():
        # 非交互终端:读取 stdin 的第一行(支持 echo "y" | 自动化)
        print()
        try:
            sys.stdout.write("  是否参考这些修改意见? [y/n/s(选择)] (默认 y, stdin): ")
            sys.stdout.flush()
            resp = input().strip().lower()
        except EOFError:
            print("(stdin 结束,跳过 INCAR 修改。用 --fix-incar 强制应用)")
            return
        # 走和交互相同的分支
        if resp in ("n", "no"):
            print("  保留原版 INCAR")
            return
        elif resp in ("s", "select"):
            to_apply = interactive_select(issues)
            if not to_apply:
                print("  保留原版 INCAR")
                return
        else:
            # y / 回车 / 任何其他值 = 全部 P0/P1
            to_apply = [i for i in issues if i[0] in ("P0", "P1")]
            if not to_apply:
                print("  没有 P0/P1 建议可应用")
                return
    else:
        print()
        sys.stdout.write("  是否参考这些修改意见? [y/n/s(选择)] (默认 y): ")
        sys.stdout.flush()
        resp = input().strip().lower()

        if resp in ("n", "no"):
            print("  保留原版 INCAR")
            return
        elif resp in ("s", "select"):
            to_apply = interactive_select(issues)
            if not to_apply:
                print("  保留原版 INCAR")
                return
        else:
            # y 或回车 = 全部 P0/P1
            to_apply = [i for i in issues if i[0] in ("P0", "P1")]
            if not to_apply:
                print("  没有 P0/P1 建议可应用")
                return

    if not Path("INCAR").exists():
        print("  ✗ INCAR 不存在")
        return

    with open("INCAR") as f:
        lines = f.readlines()

    new_lines = []
    replaced_keys = set()
    for line in lines:
        matched = False
        if "=" in line and not line.strip().startswith("#"):
            key = line.split("=", 1)[0].strip().upper()
            for level, msg, *rest in to_apply:
                if rest and rest[0] == key and rest[0] not in replaced_keys:
                    new_val = rest[2] if len(rest) >= 3 else None
                    if new_val:
                        comment_after = line.split("#", 1)[1] if "#" in line else ""
                        new_line = f"{key} = {new_val}"
                        if comment_after:
                            new_line += f"   # {comment_after.strip()}"
                        new_lines.append(new_line + "\n")
                        print(f"  {key}: {rest[1] or '(未设置)'} → {new_val}")
                        replaced_keys.add(key)
                        matched = True
                        break
        if not matched:
            new_lines.append(line)

    # 添加新键
    existing_keys = set()
    for line in lines:
        if "=" in line and not line.strip().startswith("#"):
            existing_keys.add(line.split("=", 1)[0].strip().upper())

    for level, msg, *rest in to_apply:
        if rest and rest[0] not in existing_keys and rest[0] not in replaced_keys:
            key = rest[0]
            new_val = rest[2] if len(rest) >= 3 else None
            if new_val:
                new_lines.append(f"\n{key} = {new_val}    # 自动添加\n")
                print(f"  +{key} = {new_val}  (新增)")
                replaced_keys.add(key)

    with open("INCAR", "w") as f:
        f.writelines(new_lines)
    print(f"  ✓ INCAR 已更新")


def interactive_select(issues):
    """让用户逐项选择要应用的修改。

    返回选中的 issues 子集。
    """
    print()
    print("  可用的修改项:")
    for i, (level, msg, *rest) in enumerate(issues, 1):
        icon = {"P0": "🔴", "P1": "⚠️ ", "P2": "💡"}.get(level, "•")
        if rest:
            key, old, new = rest
            print(f"    {i}. {icon} [{level}] {key}: {old or '(未设置)'} → {new}")
        else:
            print(f"    {i}. {icon} [{level}] {msg}")

    print()
    sys.stdout.write("  选哪几项(逗号分隔,如 1,3,5; a=全部;n=不改) [a]: ")
    sys.stdout.flush()
    try:
        resp = input().strip().lower()
    except EOFError:
        # stdin 没了,默认全选(s 模式 = 看选项后默认接受)
        print("(stdin 结束,默认全选)")
        return list(issues)

    if resp in ("n", "no"):
        return []
    if resp in ("", "a", "all"):
        # 默认(空输入)=全部应用
        return list(issues)

    selected = []
    for part in resp.split(","):
        part = part.strip()
        try:
            idx = int(part) - 1
            if 0 <= idx < len(issues):
                selected.append(issues[idx])
        except ValueError:
            pass

    return selected


def input_file_names():
    names = ["POSCAR", "INCAR", "KPOINTS", "POTCAR", "runvasp.pbs"]
    if Path("vdw_kernel.bindat").exists():
        names.append("vdw_kernel.bindat")
    return names


def missing_input_files():
    return [name for name in input_file_names() if not Path(name).is_file() or not Path(name).stat().st_size]


def write_run_manifest(ctx, args, cif_path, status="prepared", error=None):
    """把这次准备的结果落到 run.json(单个 run 的事实来源)。"""
    files = {}
    for name in input_file_names():
        p = Path(name)
        if p.exists():
            files[name] = {"path": f"input/{name}", "sha256": run_module.sha256(p)}

    run_module.write_manifest(ctx["run_dir"], {
        "schema_version": 2,
        "project_id": ctx["project_id"],
        "stage": run_module.stage_dir_name(STAGE),
        "run_id": ctx["run_id"],
        "status": status,
        "error": error,
        "dependencies": [],
        "job_id": None,
        # 提交成功后由 vasp_go 回填 remote_directory
        "remote_directory": None,
        "remote_planned": ctx["remote_dir"],
        "remote_base": ctx["project_data"]["remote_base"],
        "system_title": args.system or ctx["project_id"],
        "source_cif": str(cif_path),
        "input_files": files,
        "timestamps": {"prepared_at" if status=="prepared" else "prepare_failed_at": run_module.now()},
    })


def step_summary(args, ctx=None, prepared=True):
    """步骤 5: 总结"""
    missing=missing_input_files()
    prepared=prepared and not missing
    header("步骤 5/5: 准备完成" if prepared else "输入准备失败，未提交计算")
    files = ["POSCAR", "INCAR", "KPOINTS", "POTCAR", "runvasp.pbs"]
    if Path("vdw_kernel.bindat").exists():
        files.append("vdw_kernel.bindat")
    print("  生成的文件:")
    for f in files:
        p = Path(f)
        if p.is_file() and p.stat().st_size:
            size = p.stat().st_size
            print(f"    ✓ {f}  ({size} bytes)")
        else:
            print(f"    ✗ {f}  (缺失)")

    print()
    if not prepared:
        print("  必要输入未就绪，不会提示上传或提交。")
        if ctx is not None:
            print(f"  日志: {run_module.log_dir(ctx['run_dir']) / 'potcar-generation.log'}")
            print(f"{RUNDIR_MARKER} {ctx['run_dir']}")
        return
    if ctx is None:
        # --in-place / --output-dir:调用方自己管路径,只能给通用提示
        print("  接下来:")
        print("    1. 确认 runvasp.pbs 的 -N 任务名")
        print(f"    2. s_put . -r {project_module.DEFAULT_REMOTE_BASE}/<任务名>")
        print(f"    3. s_run 'cd {project_module.DEFAULT_REMOTE_BASE}/<任务名> "
              "&& qsub runvasp.pbs'")
        return

    remote = ctx["remote_dir"]
    print(f"  本地 run: {ctx['run_dir']}")
    print(f"  远端 run: {remote}")
    print("  接下来(s_vasp_go 会自动做):")
    print(f"    1. s_put . -r {remote}")
    print(f"    2. s_run 'cd {remote} && qsub runvasp.pbs'")
    print(f"    3. 结果回收到 {ctx['run_dir']}/output 和 /.run/logs")
    # 机器可读:run 编号在这里分配,上层靠这一行拿到路径
    print(f"{RUNDIR_MARKER} {ctx['run_dir']}")


def main():
    ap = argparse.ArgumentParser(
        description="VASP 计算准备:CIF→POSCAR + 输入文件 + 参数分析",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("cif", nargs="?", help="输入 CIF 文件(可选,若只分析可省)")
    ap.add_argument("--analyze-only", action="store_true",
                    help="只分析现有文件,不重新生成")
    ap.add_argument("--model-poscar", help="使用已选定模型 POSCAR 原始字节，不转换或修改晶胞")
    ap.add_argument("--model-poscar-sha256", help="选定模型 POSCAR 的哈希")
    ap.add_argument("--no-vacuum", action="store_true", help="不加真空层")
    ap.add_argument("--vacuum", type=float, default=20.0, help="真空层厚度,默认 20Å")
    ap.add_argument("--force-vacuum", action="store_true",
                    help="强制覆盖现有真空")
    ap.add_argument("--poscar", default="POSCAR", help="POSCAR 输出路径")
    ap.add_argument("--incar-template", default="opt/INCAR",
                    help="INCAR 模板名(在 templates/ 下)")
    ap.add_argument("--kpoints-template", default="opt/KPOINTS",
                    help="KPOINTS 模板名")
    ap.add_argument("--potcar-dir", help="覆盖 POTCAR 路径")
    ap.add_argument("--no-ssh", action="store_true",
                    help="POTCAR 不通过 SSH 读")
    ap.add_argument("--system", "-s", help="设置 INCAR 中 SYSTEM 字段(如 'Au-Graphdiyne')")
    ap.add_argument("--force", action="store_true",
                    help="强制覆盖已存在的 INCAR/KPOINTS")
    ap.add_argument("--no-interactive", action="store_true",
                    help="不交互(自动跳过 INCAR 修改)")
    ap.add_argument("--yes", "-y", action="store_true",
                    help="非交互模式下自动应用 P0/P1 建议")
    ap.add_argument("--in-place", action="store_true",
                    help="在当前目录操作(不建子目录)")
    ap.add_argument("--output-dir", "-o",
                    help="自定义输出目录(绕过 workspaces 结构)")
    ap.add_argument("--project", "-p",
                    help="项目名(默认取 --system,再默认取 CIF 文件名);"
                         "对应 workspaces/<项目>/ 和服务器 <remote_base>/<项目>/")
    ap.add_argument("--run",
                    help="指定 run 编号如 run-002(默认自动取下一个,不覆盖旧 run)")
    args = ap.parse_args()

    if args.analyze_only:
        issues = step_analyze(args)
        apply_fixes(issues, auto=args.yes)
        return

    if not args.cif:
        sys.exit("请提供 CIF 文件路径,或使用 --analyze-only")

    # 必须先转绝对路径:setup_workdir 会 chdir,之后相对路径就失效了
    cif_path = Path(args.cif).expanduser().resolve()
    if not cif_path.exists():
        sys.exit(f"找不到 CIF: {cif_path}")

    try:
        _workdir, ctx = setup_workdir(args, cif_path)
    except (FileExistsError, ValueError) as e:
        sys.exit(str(e))

    if args.model_poscar:
        copy_model_poscar(args.model_poscar, args.model_poscar_sha256, args.poscar)
    else:
        step_cif_to_poscar(cif_path, args)
    step_copy_templates(args)
    potcar_ok = step_gen_potcar(args, ctx)
    missing=missing_input_files()
    if not potcar_ok or missing:
        reason="POTCAR 生成失败，见 .run/logs/potcar-generation.log" if not potcar_ok else "缺少有效输入："+", ".join(missing)
        if ctx is not None:
            write_run_manifest(ctx,args,cif_path,status="prepare_failed",error=reason)
        step_summary(args,ctx,prepared=False)
        sys.exit(1)
    issues = step_analyze(args, ctx)

    if potcar_ok:
        if args.no_interactive and not args.yes:
            print("\n(非交互模式,跳过 INCAR 修改。用 --yes 自动应用 P0/P1 建议)")
        else:
            apply_fixes(issues, auto=args.yes or args.no_interactive)

    if ctx is not None:
        write_run_manifest(ctx, args, cif_path)

    step_summary(args, ctx)
    if not potcar_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
