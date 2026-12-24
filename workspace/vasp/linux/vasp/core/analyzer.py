#!/usr/bin/env python3
"""
analyzer.py - VASP INCAR/KPOINTS 参数分析器

检查项:
  - KPAR 与 KPOINTS 是否整除
  - LWAVE / LCHARG 是否设置(影响续算)
  - MAGMOM 是否与 POSCAR 元素对应
  - ISPIN 是否合理(基于元素磁性)
  - ISIF 是否适合(2D/bulk)
  - ENCUT 与 POTCAR ENMAX 关系
  - vdW 修正建议
"""

import os
import re
from pathlib import Path


MAGNETIC_ELEMENTS = {
    "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu",
    "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag",
    "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt", "Au",
    "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy",
    "Ho", "Er", "Tm", "Yb",
}

VDW_ELEMENTS = {
    "C", "N", "O", "F", "S", "Cl", "Se", "Br", "Te", "I",
}


def parse_incar(path):
    """解析 INCAR 文件,返回 {key: value} 字典。"""
    params = {}
    if not os.path.exists(path):
        return params
    with open(path) as f:
        for line in f:
            line = line.split("#")[0].strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().upper()
            v = v.strip()
            params[k] = v
    return params


def parse_kpoints(path):
    """解析 KPOINTS 文件,返回 (mesh, mode)。"""
    if not os.path.exists(path):
        return None, None
    with open(path) as f:
        lines = [l.strip() for l in f.readlines() if l.strip()]
    if len(lines) < 4:
        return None, None

    # 第 2 行是点数(0 = 自动),第 3 行是模式
    try:
        n_kpoints = int(lines[1])
    except ValueError:
        n_kpoints = 0

    mode = lines[2] if len(lines) > 2 else ""
    mesh = None
    if len(lines) >= 4 and n_kpoints == 0:
        parts = lines[3].split()
        if len(parts) >= 3:
            try:
                mesh = tuple(int(p) for p in parts[:3])
            except ValueError:
                pass
    return mesh, mode


def parse_poscar(path):
    """解析 POSCAR,返回 (元素列表, 元素计数, 总原子数)。

    VASP5 格式(有元素行):
      注释 / scale / a1 / a2 / a3 / C H ... / counts / Selective / Direct / atoms

    VASP4 格式(无元素行):
      注释 / scale / a1 / a2 / a3 / Direct / atoms
    """
    if not os.path.exists(path):
        return None, None, 0
    with open(path) as f:
        lines = f.readlines()

    if len(lines) < 7:
        return None, None, 0

    ELE_RE = re.compile(r"^[A-Z][a-z]?$")

    # 找出所有"全是元素名"的行,要求下一行是整数计数
    candidates = []
    for i in range(min(8, len(lines) - 1)):
        parts = lines[i].split()
        if not parts:
            continue
        if not all(ELE_RE.match(p) for p in parts):
            continue
        # 下一行必须是正整数列表,且元素数和整数个数一致
        next_parts = lines[i + 1].split()
        if not next_parts:
            continue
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
        # VASP4 格式:无元素行,只能从原子位置推断(此处返回空)
        return None, None, 0

    # 取最后一个匹配的(应对 ASE 把元素写在第 0 行当注释、第 5 行才是真元素的情况)
    elem_line_idx, elements, counts = candidates[-1]
    total = sum(counts)
    return elements, dict(zip(elements, counts)), total


def read_potcar_enmax(potcar_path):
    """从 POTCAR 文件读 ENMAX (eV)。"""
    if not os.path.exists(potcar_path):
        return None
    try:
        with open(potcar_path) as f:
            for line in f:
                if "ENMAX" in line and "=" in line:
                    # 格式: "ENMAX  =  400.000; ENMIN  =  300.000 eV"
                    m = re.search(r"ENMAX\s*=\s*([0-9]+\.?[0-9]*)", line)
                    if m:
                        try:
                            return float(m.group(1))
                        except ValueError:
                            pass
    except (IOError, UnicodeDecodeError):
        pass
    return None


def kpoints_total_in_bz(mesh):
    """估算 BZ 中总 k 点数(不考虑对称性,粗略估计)。"""
    if not mesh:
        return 0
    return mesh[0] * mesh[1] * mesh[2]


def kpoints_divisors(n):
    """返回 n 的所有整除因子。"""
    return [i for i in range(1, n + 1) if n % i == 0]


def analyze_magmom(magmom_str, elements, counts):
    """检查 MAGMOM 是否与 POSCAR 元素对应。返回 (ok, message, suggestion)。"""
    if not magmom_str:
        return None, "MAGMOM 未设置", "32*0.0"

    # 解析 MAGMOM 字符串,如 "72*0.0 1*2.0"
    total_from_magmom = 0
    parts = magmom_str.split()
    for part in parts:
        if "*" in part:
            n_str, val = part.split("*")
            try:
                total_from_magmom += int(n_str)
            except ValueError:
                pass

    expected_total = sum(counts.values())
    if total_from_magmom != expected_total:
        msg = f"MAGMOM 给出 {total_from_magmom} 个磁矩,POSCAR 有 {expected_total} 个原子"
        suggestion = "*".join([f"{counts[e]}" for e in elements]) + "*0.0"
        return False, msg, suggestion
    return True, f"MAGMOM ({total_from_magmom}) 与原子数匹配", None


def make_magmom_from_elements(elements, counts):
    """根据元素生成 MAGMOM 字符串。有磁性元素给初值,其他给 0。"""
    parts = []
    for e in elements:
        n = counts[e]
        if e in MAGNETIC_ELEMENTS:
            mag = 5.0 if e in {"Fe", "Co", "Ni", "Mn", "Cr"} else 3.0
            parts.append(f"{n}*{mag}")
        else:
            parts.append(f"{n}*0.0")
    return " ".join(parts)


def analyze(incar_path, kpoints_path, poscar_path, potcar_path=None):
    """主分析函数,返回 (issues, info) 两个列表。"""
    issues = []
    info = []

    incar = parse_incar(incar_path)
    mesh, kp_mode = parse_kpoints(kpoints_path)
    elements, counts, total_atoms = parse_poscar(poscar_path)

    # --- 系统信息 ---
    if elements and counts:
        info.append(f"元素: {' '.join(elements)} ({', '.join(f'{e}={counts[e]}' for e in elements)})")
        info.append(f"总原子数: {total_atoms}")
        has_magnetic = any(e in MAGNETIC_ELEMENTS for e in elements)
        has_vdw = any(e in VDW_ELEMENTS for e in elements)
        if has_magnetic:
            mag_list = [e for e in elements if e in MAGNETIC_ELEMENTS]
            info.append(f"包含磁性元素: {', '.join(mag_list)}")
        if has_vdw:
            info.append(f"包含 vdW 敏感元素(C/N/O/卤素/S/Se/Te): 建议开 vdW 修正")
    else:
        issues.append(("P0", "无法解析 POSCAR 元素,请检查文件格式"))

    # --- KPAR 检查 ---
    if "KPAR" in incar and mesh:
        try:
            kpar = int(incar["KPAR"])
        except ValueError:
            kpar = 0
        if kpar > 1:
            total_kpts = kpoints_total_in_bz(mesh)
            divisors = kpoints_divisors(total_kpts)
            if kpar not in divisors or kpar > mesh[2]:
                # 选第一个合理的 KPAR(从 divisors 中,不超过 mesh[2])
                candidates = [d for d in divisors if d <= mesh[2]]
                best = candidates[0] if candidates else 1
                msg = f"KPAR={kpar} 与 KPOINTS={mesh} 总 k 点数({total_kpts})不整除或 z 方向({mesh[2]})k 点不够"
                issues.append(("P0", f"[KPAR] {msg}", "KPAR", str(kpar), str(best)))
            else:
                info.append(f"KPAR={kpar} 与 KPOINTS 兼容 ✓")

    # --- LWAVE / LCHARG 检查 ---
    if "LWAVE" not in incar:
        issues.append(("P1", "[LWAVE] 未设置,默认 FALSE,优化结束不保存 WAVECAR,无法后续续算",
                       "LWAVE", None, ".TRUE."))
    else:
        info.append(f"LWAVE={incar['LWAVE']} ✓")

    if "LCHARG" not in incar:
        issues.append(("P1", "[LCHARG] 未设置,默认 FALSE,不保存 CHGCAR,后续 Bader/DOS 没法做",
                       "LCHARG", None, ".TRUE."))
    else:
        info.append(f"LCHARG={incar['LCHARG']} ✓")

    # --- MAGMOM 检查 ---
    if elements and counts:
        ok, msg, sugg = analyze_magmom(incar.get("MAGMOM"), elements, counts)
        if ok is False:
            full_sugg = sugg if sugg else "按 POSCAR 元素重写"
            issues.append(("P1", f"[MAGMOM] {msg}", "MAGMOM", incar.get("MAGMOM", ""), full_sugg))
        elif ok is None:
            suggested = make_magmom_from_elements(elements, counts)
            issues.append(("P1", f"[MAGMOM] {msg}", "MAGMOM", None, suggested))
        else:
            info.append(f"MAGMOM ✓ ({msg})")

    # --- ISPIN 检查 ---
    if elements and counts:
        has_magnetic = any(e in MAGNETIC_ELEMENTS for e in elements)
        ispin = incar.get("ISPIN", "1")
        if has_magnetic and ispin == "1":
            issues.append(("P1", f"[ISPIN] 含磁性元素但 ISPIN=1,可能错失磁性态",
                           "ISPIN", "1", "2"))
        elif not has_magnetic and ispin == "2":
            issues.append(("P2", "[ISPIN] 体系无非磁元素,ISPIN=2 浪费 2-3 倍时间",
                           "ISPIN", "2", "1"))

    # --- ISIF 检查(粗略,2D vs bulk)---
    if elements and counts:
        isif = incar.get("ISIF", "2")
        info.append(f"ISIF={isif}(如要固定 c 轴: ISIF=2;要全部优化: ISIF=3)")

    # --- vdW 检查 ---
    if elements and counts:
        has_vdw = any(e in VDW_ELEMENTS for e in elements)
        has_vdw_incar = "LUSE_VDW" in incar or "IVDW" in incar
        if has_vdw and not has_vdw_incar:
            issues.append(("P2", "[vdW] 含 vdW 敏感元素但未设 vdW 修正(层状/有机推荐开)",
                           "LUSE_VDW", None, ".TRUE."))
            issues.append(("P2", "  同上,IVDW=11 = Grimme D3(BJ)",
                           "IVDW", None, "11"))

    # --- ENCUT vs POTCAR ENMAX ---
    if potcar_path and "ENCUT" in incar:
        try:
            encut = float(incar["ENCUT"])
        except (ValueError, TypeError):
            encut = None
        if encut is not None:
            try:
                enmax = read_potcar_enmax(potcar_path)
            except (IOError, OSError):
                enmax = None
            if enmax:
                recommended = enmax * 1.3
                info.append(f"POTCAR ENMAX={enmax} eV,推荐 ENCUT ≥ {recommended:.0f} eV")
                if encut < enmax:
                    issues.append(("P0", f"[ENCUT] 当前 {encut} < POTCAR ENMAX ({enmax}),可能不收敛",
                                   "ENCUT", str(encut), str(int(recommended))))
                elif encut < recommended:
                    issues.append(("P2", f"[ENCUT] 当前 {encut} < 推荐值 {recommended:.0f} (=ENMAX×1.3)",
                                   "ENCUT", str(encut), str(int(recommended))))
                else:
                    info.append(f"ENCUT={encut} ≥ {recommended:.0f} ✓")

    # --- POTIM / EDIFFG ---
    if "POTIM" in incar:
        try:
            potim = float(incar["POTIM"])
            if potim < 0.3:
                issues.append(("P2", f"[POTIM] 当前 {potim} 偏小,IBRION=2 标准 0.5,加速 ~2 倍",
                               "POTIM", str(potim), "0.5"))
        except ValueError:
            pass

    if "EDIFFG" in incar:
        ediffg = incar["EDIFFG"]
        try:
            val = abs(float(ediffg))
            if ediffg.startswith("-") and val >= 0.02:
                pass  # OK
            elif ediffg.startswith("-") and val < 0.02:
                issues.append(("P2", f"[EDIFFG] 当前 {ediffg} 偏松,标准 -0.02",
                               "EDIFFG", ediffg, "-0.02"))
        except ValueError:
            pass

    # --- KPOINTS 检查 ---
    if mesh:
        info.append(f"KPOINTS: {mesh[0]}×{mesh[1]}×{mesh[2]} {kp_mode}(OPT 阶段足够,SCF/DOS 需加密)")
    else:
        info.append(f"KPOINTS: 自动生成模式 ({kp_mode})")

    return issues, info


def format_report(issues, info, system_name="未命名"):
    """格式化输出报告。"""
    lines = []
    lines.append("=" * 60)
    lines.append(f"  VASP 参数分析报告 - {system_name}")
    lines.append("=" * 60)

    lines.append("\n【1】系统信息")
    for item in info:
        lines.append(f"  • {item}")

    lines.append("\n【2】参数检查结果")

    if not issues:
        lines.append("  ✓ 所有检查通过,未发现明显问题")
    else:
        for level, msg, *rest in issues:
            icon = {"P0": "🔴", "P1": "⚠️ ", "P2": "💡"}.get(level, "•")
            lines.append(f"  {icon} [{level}] {msg}")
            if rest:
                key, old, new = rest
                lines.append(f"      建议: {key}: {old or '(未设置)'} → {new}")

    lines.append("\n" + "=" * 60)
    return "\n".join(lines)
