#!/usr/bin/env python3
"""
cif2poscar.py - CIF 文件转 VASP POSCAR(2D 材料版)

功能:
  - 读取 CIF(用 ASE)
  - 自动检测 2D(c > 15 A 或已有大真空)
  - 2D 材料自动补/加 20 A 真空层
  - 输出 VASP5 POSCAR(带元素符号)

用法:
  python3 cif2poscar.py input.cif
  python3 cif2poscar.py input.cif --vacuum 15
  python3 cif2poscar.py input.cif --no-vacuum --output POSCAR
"""

import argparse
import sys
from pathlib import Path

try:
    from ase.io import read, write
    import numpy as np
except ImportError:
    sys.exit("缺少依赖 ase,请运行: pip install ase\n"
             "或: sudo apt install python3-ase (Ubuntu)")


def detect_2d(atoms, vacuum_threshold=15.0):
    """
    检测是否为 2D 材料。

    判定策略(任一满足即视为 2D):
      - c 轴长度 > 30 Å(大胞,典型 2D)
      - 已有真空 > 10 Å(明显是 2D 结构)
      - 原子在 z 方向非常薄(z_extent < 2 Å)

    返回 (is_2d, current_vacuum)
    """
    cell = atoms.get_cell()
    c_len = float(cell[2][2])
    frac = atoms.get_scaled_positions()

    z_extent_frac = frac[:, 2].max() - frac[:, 2].min()
    z_extent_abs = z_extent_frac * c_len
    vacuum = c_len - z_extent_abs

    is_planar = z_extent_abs < 2.0
    is_large_cell = c_len > 30.0
    has_big_vacuum = vacuum > 10.0

    if is_large_cell or has_big_vacuum or is_planar:
        return True, vacuum
    return False, vacuum


def add_vacuum(atoms, vacuum_angstrom=20.0):
    """在 c 方向添加指定厚度的真空层。"""
    cell = atoms.get_cell()
    frac = atoms.get_scaled_positions()
    z_min = frac[:, 2].min()
    z_max = frac[:, 2].max()
    z_extent = z_max - z_min

    new_c_len = cell[2][2] * z_extent + vacuum_angstrom

    new_cell = cell.copy()
    new_cell[2] = cell[2] / cell[2][2] * new_c_len

    new_atoms = atoms.copy()
    new_atoms.set_cell(new_cell, scale_atoms=False)
    new_frac = new_atoms.get_scaled_positions()
    shift = (1.0 - z_extent) / 2.0 - z_min
    new_frac[:, 2] = new_frac[:, 2] + shift
    new_atoms.set_scaled_positions(new_frac)
    return new_atoms


def write_poscar(atoms, output_path):
    """写 VASP5 POSCAR(包含元素符号行)。"""
    write(output_path, atoms, format="vasp", direct=True, sort=False)


def main():
    ap = argparse.ArgumentParser(description="CIF → POSCAR (2D 材料专用)")
    ap.add_argument("cif", help="输入 CIF 文件路径")
    ap.add_argument("--vacuum", type=float, default=20.0,
                    help="2D 真空层厚度(Å),默认 20")
    ap.add_argument("--no-vacuum", action="store_true",
                    help="不加真空(用于已经处理好的 2D CIF)")
    ap.add_argument("--force-vacuum", action="store_true",
                    help="强制覆盖现有真空,加到 --vacuum 厚度")
    ap.add_argument("--output", "-o", default="POSCAR",
                    help="输出文件名,默认 POSCAR")
    ap.add_argument("--detect-threshold", type=float, default=15.0,
                    help="2D 判定阈值(c 长度,Å),默认 15")
    args = ap.parse_args()

    cif_path = Path(args.cif)
    if not cif_path.exists():
        sys.exit(f"找不到文件: {cif_path}")

    print(f"读取 {cif_path} ...")
    atoms = read(str(cif_path))

    n_atoms = len(atoms)
    cell = atoms.get_cell()
    a_len = float(np.linalg.norm(cell[0]))
    b_len = float(np.linalg.norm(cell[1]))
    c_len = float(np.linalg.norm(cell[2]))

    symbols = atoms.get_chemical_symbols()
    elements = sorted(set(symbols), key=symbols.index)
    counts = {e: symbols.count(e) for e in elements}

    print(f"\n--- 系统信息 ---")
    print(f"  元素: {' '.join(elements)}")
    print(f"  原子数: {n_atoms}  ({', '.join(f'{e}={counts[e]}' for e in elements)})")
    print(f"  晶格: a={a_len:.3f}  b={b_len:.3f}  c={c_len:.3f} Å")

    is_2d, current_vacuum = detect_2d(atoms, args.detect_threshold)
    print(f"  2D 检测: {'是' if is_2d else '否'} (当前真空 ≈ {current_vacuum:.2f} Å)")

    if args.no_vacuum:
        print("\n  [跳过] --no-vacuum 已指定,不修改")
    elif args.force_vacuum and is_2d:
        print(f"\n  [强制] --force-vacuum 已指定,加 {args.vacuum} Å ...")
        atoms = add_vacuum(atoms, args.vacuum)
        new_c = float(np.linalg.norm(atoms.get_cell()[2]))
        print(f"        新 c = {new_c:.3f} Å")
    elif is_2d:
        # 如果已有合理真空(>5Å),尊重用户,不修改
        if current_vacuum >= 5.0:
            print(f"\n  [跳过] 已检测到真空 {current_vacuum:.1f} Å,尊重建模时的设置,不修改")
            print(f"        (如要强制覆盖,用 --force-vacuum)")
        else:
            print(f"\n  [处理] 当前真空仅 {current_vacuum:.1f} Å,加 {args.vacuum} Å ...")
            atoms = add_vacuum(atoms, args.vacuum)
            new_c = float(np.linalg.norm(atoms.get_cell()[2]))
            print(f"        新 c = {new_c:.3f} Å")
    else:
        print("\n  [跳过] 非 2D 材料,不加真空")

    out_path = Path(args.output)
    write_poscar(atoms, str(out_path))
    print(f"\n  ✓ 已写入: {out_path}")
    print(f"\n  后续: 用 s_vasp_prep 检查 INCAR/KPOINTS/POTCAR")
    print(f"        python3 ~/school-server-tools/linux/vasp/stages/opt.py {cif_path.name}")


if __name__ == "__main__":
    main()
