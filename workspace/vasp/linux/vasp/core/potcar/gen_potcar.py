#!/usr/bin/env python3
"""
gen_potcar.py - 从 POTCAR 库拼装完整 POTCAR

用法:
  python3 gen_potcar.py [POSCAR] [选项]
  
  默认读取当前目录的 POSCAR,输出到 ./POTCAR

选项:
  --config PATH    配置文件路径(默认 core/potcar/config.json)
  --potcar-dir DIR 直接指定 POTCAR 库根目录
  --output PATH    输出路径(默认 ./POTCAR)
  --dry-run        只打印不生成
"""

import argparse
import json
import os
import re
import tempfile
import subprocess
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
TOOLS_ROOT = SCRIPT_DIR.parents[1]
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
if str(TOOLS_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT.parent))
DEFAULT_CONFIG = SCRIPT_DIR / "config.json"


def load_config(path):
    if not path.exists():
        sys.exit(f"找不到配置: {path}\n"
                 "请在 core/potcar/config.json 中设置 potcar_dir")
    with open(path) as f:
        return json.load(f)


def get_elements_from_poscar(poscar_path):
    """从 POSCAR 读元素列表(支持 VASP4/VASP5)。

    VASP 规则: POTCAR 元素顺序必须严格对应 POSCAR 中的元素顺序和原子数顺序。
    """
    if not poscar_path.exists():
        sys.exit(f"找不到 POSCAR: {poscar_path}")
    with open(poscar_path) as f:
        lines = [l.rstrip() for l in f.readlines()]

    # VASP5: 找元素行(全是字母)
    import re
    ELE_RE = re.compile(r"^[A-Z][a-z]?$")
    candidates = []
    for i, line in enumerate(lines[:10]):
        parts = line.split()
        if not parts:
            continue
        if not all(ELE_RE.match(p) for p in parts):
            continue
        # 下一行必须是整数计数,且元素数 == 整数个数
        next_parts = lines[i + 1].split() if i + 1 < len(lines) else []
        try:
            counts = [int(x) for x in next_parts]
        except ValueError:
            continue
        if len(counts) != len(parts):
            continue
        if any(c <= 0 for c in counts):
            continue
        candidates.append((i, parts, counts))

    if not candidates:
        sys.exit("POSCAR 是 VASP4 格式,无法识别元素。"
                 "请用 VASP5 格式的 POSCAR(包含元素符号行)。")

    # 取最后一个匹配(应对 ASE 把元素写在第 0 行当注释、第 5 行才是真元素的情况)
    _, elements, counts = candidates[-1]
    return elements, counts


def get_elements_with_counts(poscar_path):
    """返回 (元素列表, 元素对应原子数, 总原子数)。

    用于在 POTCAR 拼接前显示顺序信息,确保和 POSCAR 一致。
    """
    elements, counts = get_elements_from_poscar(poscar_path)
    element_counts = list(zip(elements, counts))
    total = sum(counts)
    return elements, element_counts, total


def resolve_potcar_path(template, potcar_dir, element):
    """根据模板解析 POTCAR 路径。"""
    return template.format(potcar_dir=potcar_dir, element=element)


def ssh_cat(remote_path):
    """Read via the configured JumpServer transfer, without shell-output contamination."""
    from server_sync import JumpSession, load_config
    session = JumpSession(load_config())
    try:
        session.open()
        with tempfile.TemporaryDirectory(prefix='vasp-potcar-') as folder:
            target=Path(folder)/'POTCAR'
            session.download(remote_path,target)
            return target.read_text() if target.is_file() and target.stat().st_size else None
    except (OSError,RuntimeError,TimeoutError) as exc:
        print(f"远端 POTCAR 读取失败：{remote_path} ({type(exc).__name__})",file=sys.stderr)
        return None
    finally:
        session.close()


def validate_segment(content,element):
    titles=re.findall(r'^\s*TITEL\s*=\s*PAW_PBE\s+(\S+)',content,re.M)
    if len(titles)!=1 or titles[0].split('_')[0]!=element or content.count('End of Dataset')!=1:
        raise ValueError(f'{element} 的 POTCAR 段缺失、损坏或元素不匹配')


def assemble_potcar(elements, config, output_path, dry_run=False, use_ssh=True,
               element_counts=None):
    """拼装 POTCAR。先尝试本地,失败则通过 SSH。

    element_counts: 可选,[(元素, 原子数), ...],用于显示顺序信息
    """
    potcar_dir = config["potcar_dir"]
    template = config.get("structure", "{potcar_dir}/{element}/POTCAR")

    parts = []
    not_found = []
    used_ssh = False

    # 严格按 elements 列表顺序拼接(VASP 规则)
    for elem in elements:
        local_path = resolve_potcar_path(template, potcar_dir, elem)
        local_path = local_path.replace("{potcar_dir}", potcar_dir)

        content = None
        # 1. 本地读
        if os.path.exists(local_path):
            with open(local_path) as f:
                content = f.read()
        # 2. SSH 读
        elif use_ssh:
            content = ssh_cat(local_path)
            if content is not None:
                used_ssh = True

        if content is None:
            not_found.append(elem)
            continue

        try:
            validate_segment(content,elem)
        except ValueError as exc:
            sys.exit(str(exc))
        parts.append(content)

    if not_found:
        sys.exit(f"找不到元素 {not_found} 的 POTCAR\n"
                 f"  查找路径模式: {template}\n"
                 f"  替换 potcar_dir={potcar_dir}")

    # 显示顺序(关键:VASP 要求 POTCAR 顺序 == POSCAR 元素顺序)
    print(f"  POTCAR 拼接顺序(严格按 POSCAR 元素顺序):")
    if element_counts:
        for i, (e, n) in enumerate(element_counts, 1):
            print(f"    {i}. {e:3s} ({n} 原子)")
    else:
        for i, e in enumerate(elements, 1):
            print(f"    {i}. {e}")

    if dry_run:
        print(f"\n  [dry-run] 不写入文件,仅检查")
        print(f"  输出到: {output_path}")
        return

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 关键:VASP POTCAR 格式:
    # - 每段以 "End of Dataset\n" 结尾
    # - 段之间用**单**换行分隔(下一段 "PAW_PBE" 紧接着)
    # 不要多加换行,会破坏 VASP 读取
    content_parts = []
    for i, part in enumerate(parts):
        # 规范化:段末只保留一个 \n
        clean = part.rstrip("\n") + "\n"
        content_parts.append(clean)

    # 简单拼接:每段以 \n 结束,下一段紧跟其后
    content = "".join(content_parts)

    # Validate complete segments before replacing any output; never leave a partial POTCAR.
    for element,part in zip(elements,parts):validate_segment(part,element)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=output_path.parent,
                                     prefix='.POTCAR-',delete=False) as stream:
        temporary=Path(stream.name)
        try:
            stream.write(content);stream.flush()
        except BaseException:
            temporary.unlink();raise
    temporary.replace(output_path)
    size=output_path.stat().st_size
    used_note="(通过 SSH 从服务器读取)" if used_ssh else "(本地读取)"
    print(f"  ✓ 已生成: {output_path}  ({size} bytes, {len(elements)} 元素) {used_note}")
    print(f"  ✓ 验证:POTCAR 段完整，元素顺序为 {' '.join(elements)}")


def main():
    ap = argparse.ArgumentParser(description="VASP POTCAR 拼装工具")
    ap.add_argument("poscar", nargs="?", default="POSCAR",
                    help="POSCAR 文件路径(默认 ./POSCAR)")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG),
                    help=f"配置文件路径(默认 {DEFAULT_CONFIG})")
    ap.add_argument("--potcar-dir", help="直接指定 POTCAR 库根目录(覆盖 config)")
    ap.add_argument("--output", "-o", default="POTCAR",
                    help="输出文件路径(默认 ./POTCAR)")
    ap.add_argument("--dry-run", action="store_true",
                    help="只检查,不生成")
    ap.add_argument("--no-ssh", action="store_true",
                    help="禁用 SSH 读取(只用本地)")
    args = ap.parse_args()

    config = load_config(Path(args.config))
    if args.potcar_dir:
        config["potcar_dir"] = args.potcar_dir

    poscar_path = Path(args.poscar)
    elements, element_counts, total = get_elements_with_counts(poscar_path)
    print(f"从 POSCAR 读到:")
    print(f"  元素: {' '.join(elements)}")
    print(f"  总原子数: {total}")
    for e, n in element_counts:
        print(f"    {e}: {n} 原子")
    print(f"POTCAR 库: {config['potcar_dir']}")

    assemble_potcar(
        elements, config, args.output,
        dry_run=args.dry_run,
        use_ssh=not args.no_ssh,
        element_counts=element_counts,
    )


if __name__ == "__main__":
    main()
