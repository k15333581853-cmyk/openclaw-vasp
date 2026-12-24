"""POSCAR / CONTCAR parsing and derivation.

Supports VASP5 format (with element symbols line). The parser is conservative
and only reads what it needs; the writer emits canonical VASP5 form.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


COORD_RE = re.compile(
    r"^(?:c(?:artesian)?|k(?:art)?|s(?:elective)?|d(?:irect)?)\s*$",
    re.IGNORECASE,
)
SELECTIVE_RE = re.compile(r"^[Ss]$")


@dataclass
class Poscar:
    comment: str
    scale: float
    lattice: list[list[float]]              # 3 vectors, 3 components each
    coord_type: str                         # "Cartesian" or "Direct"
    selective: bool
    elements: list[str]                     # empty if VASP4
    counts: list[int]                       # empty if VASP4
    positions: list[tuple[float, float, float, tuple[bool, bool, bool]]]
    constraints: list[tuple[bool, bool, bool]] = field(default_factory=list)

    def element_counts(self) -> dict[str, int]:
        return dict(zip(self.elements, self.counts)) if self.elements else {}

    def total_atoms(self) -> int:
        return sum(self.counts) if self.counts else len(self.positions)


def load(path: Path | str) -> Poscar:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open() as f:
        raw = [line.rstrip() for line in f.readlines()]

    if not raw:
        raise ValueError(f"{path} 为空")

    comment = raw[0].strip() or "generated"
    try:
        scale = float(raw[1].strip())
    except ValueError as e:
        raise ValueError(f"{path} 第 2 行不是合法缩放系数: {raw[1]!r}") from e

    lattice = []
    for i in range(2, 5):
        vec = [float(x) for x in raw[i].split()]
        if len(vec) != 3:
            raise ValueError(f"{path} 第 {i+1} 行晶胞向量维度错误: {raw[i]!r}")
        lattice.append(vec)

    cursor = 5
    selective = False
    if cursor < len(raw) and SELECTIVE_RE.match(raw[cursor].strip()):
        selective = True
        cursor += 1

    if cursor >= len(raw):
        raise ValueError(f"{path} 缺少元素/原子数行")

    elements: list[str] = []
    counts: list[int] = []

    candidate = raw[cursor].split()
    if all(re.fullmatch(r"[A-Z][a-z]?", x) for x in candidate):
        elements = candidate
        cursor += 1
        if cursor >= len(raw):
            raise ValueError(f"{path} 缺少原子数行")
        try:
            counts = [int(x) for x in raw[cursor].split()]
        except ValueError as e:
            raise ValueError(f"{path} 原子数行无效: {raw[cursor]!r}") from e
        if len(counts) != len(elements):
            raise ValueError(f"{path} 元素数与原子数不匹配")
        cursor += 1
    else:
        try:
            counts = [int(x) for x in candidate]
        except ValueError as e:
            raise ValueError(f"{path} 第 {cursor+1} 行既不是元素行也不是原子数行: {raw[cursor]!r}") from e
        if not counts or any(c <= 0 for c in counts):
            raise ValueError(f"{path} 原子数必须为正整数")
        cursor += 1

    if cursor >= len(raw):
        raise ValueError(f"{path} 缺少坐标类型行")
    coord_line = raw[cursor].strip()
    if not COORD_RE.match(coord_line):
        raise ValueError(f"{path} 第 {cursor+1} 行坐标类型无效: {coord_line!r}")
    coord_type = "Cartesian" if coord_line.lower().startswith(("c", "k")) else "Direct"
    cursor += 1

    positions: list[tuple[float, float, float, tuple[bool, bool, bool]]] = []
    constraints: list[tuple[bool, bool, bool]] = []
    total = sum(counts) if counts else None
    if total is None:
        raise ValueError(f"{path} 缺少 VASP5 元素/原子数行")

    for _ in range(total):
        if cursor >= len(raw):
            raise ValueError(f"{path} 坐标行不足,期望 {total} 行")
        parts = raw[cursor].split()
        if len(parts) < 3:
            raise ValueError(f"{path} 坐标行格式错误: {raw[cursor]!r}")
        x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
        flags = (False, False, False)
        if selective:
            flags = (
                len(parts) > 3 and parts[3].lower() == "t",
                len(parts) > 4 and parts[4].lower() == "t",
                len(parts) > 5 and parts[5].lower() == "t",
            )
            constraints.append(flags)
        positions.append((x, y, z, flags))
        cursor += 1

    return Poscar(
        comment=comment,
        scale=scale,
        lattice=lattice,
        coord_type=coord_type,
        selective=selective,
        elements=elements,
        counts=counts,
        positions=positions,
        constraints=constraints,
    )


def write(path: Path | str, poscar: Poscar) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    lines.append(poscar.comment)
    lines.append(_format_scale(poscar.scale))
    for vec in poscar.lattice:
        lines.append("  " + "  ".join(_format_float(v) for v in vec))
    if poscar.selective:
        lines.append("S")
    if poscar.elements:
        lines.append(" ".join(poscar.elements))
        lines.append(" ".join(str(n) for n in poscar.counts))
    lines.append(poscar.coord_type)
    for i, (x, y, z, flags) in enumerate(poscar.positions):
        prefix = "  ".join(_format_float(v) for v in (x, y, z))
        if poscar.selective:
            prefix += "  " + "  ".join("T" if f else "F" for f in flags)
        lines.append("  " + prefix)

    with path.open("w") as f:
        f.write("\n".join(lines) + "\n")


def derive_combined(poscar: Poscar) -> Poscar:
    """combined = full CONTCAR, untouched."""
    return Poscar(
        comment=poscar.comment,
        scale=poscar.scale,
        lattice=[list(v) for v in poscar.lattice],
        coord_type=poscar.coord_type,
        selective=poscar.selective,
        elements=list(poscar.elements),
        counts=list(poscar.counts),
        positions=list(poscar.positions),
        constraints=list(poscar.constraints),
    )


def derive_subset(poscar: Poscar, keep_elements: Iterable[str]) -> Poscar:
    """Filter atoms to keep only those whose species is in keep_elements.

    The output preserves lattice, scale, coord_type and the order of atoms
    within each species block. Element ordering follows the input element list.
    """
    keep_set = set(keep_elements)
    if set(poscar.elements) & keep_set != keep_set:
        missing = keep_set - set(poscar.elements)
        raise ValueError(f"keep_elements {missing} 不在 POSCAR 元素列表中")

    new_elements = [e for e in poscar.elements if e in keep_set]
    new_counts: list[int] = []
    new_positions: list[tuple[float, float, float, tuple[bool, bool, bool]]] = []
    new_constraints: list[tuple[bool, bool, bool]] = []

    cursor = 0
    for species, count in zip(poscar.elements, poscar.counts):
        if species in keep_set:
            new_counts.append(count)
            for _ in range(count):
                new_positions.append(poscar.positions[cursor])
                if poscar.selective:
                    new_constraints.append(poscar.constraints[cursor])
                cursor += 1
        else:
            cursor += count

    return Poscar(
        comment=f"{poscar.comment} (subset {','.join(new_elements)})",
        scale=poscar.scale,
        lattice=[list(v) for v in poscar.lattice],
        coord_type=poscar.coord_type,
        selective=poscar.selective,
        elements=new_elements,
        counts=new_counts,
        positions=new_positions,
        constraints=new_constraints,
    )


def verify_lattice_identical(*poscars: Poscar) -> bool:
    if not poscars:
        return True
    ref = poscars[0]
    for p in poscars[1:]:
        if p.scale != ref.scale:
            return False
        for v1, v2 in zip(p.lattice, ref.lattice):
            for a, b in zip(v1, v2):
                if not _nearly(a, b):
                    return False
    return True


def _nearly(a: float, b: float, tol: float = 1e-8) -> bool:
    return abs(a - b) < tol


def _format_scale(s: float) -> str:
    if s == int(s):
        return str(int(s))
    return f"{s:.10f}".rstrip("0").rstrip(".")


def _format_float(v: float) -> str:
    if v == 0:
        return "0"
    if abs(v - round(v)) < 1e-12 and abs(v) < 1e9:
        return str(int(round(v)))
    s = f"{v:.10f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s
