"""INCAR template rendering and parsing.

Templates use {{name}} placeholders. Comments (lines starting with '#')
and blank lines pass through. A substitution applies only when its value
is truthy, so optional keys (magnetism, KPAR, etc.) can be omitted.
"""

import re
from pathlib import Path
from typing import Any


PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_\.]+)\s*\}\}")


def render(text: str, substitutions: dict[str, Any]) -> str:
    def replace(match: re.Match) -> str:
        key = match.group(1)
        if key not in substitutions:
            return match.group(0)
        value = substitutions[key]
        if value is None or value == "" or value is False:
            return match.group(0)
        return str(value)

    return PLACEHOLDER_RE.sub(replace, text)


def render_file(template_path: Path | str, substitutions: dict[str, Any]) -> str:
    text = Path(template_path).read_text()
    return render(text, substitutions)


def parse(path: Path | str) -> dict[str, str]:
    """Parse a VASP INCAR into a dict (uppercase keys, comment stripped)."""
    result: dict[str, str] = {}
    with Path(path).open() as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().upper()
            value = value.strip()
            if key:
                result[key] = value
    return result


def diff(current: dict[str, str], template: dict[str, str]) -> list[str]:
    """Return a list of human-readable discrepancies between current INCAR
    and a baseline template."""
    diffs: list[str] = []
    for key, expected in template.items():
        actual = current.get(key)
        if actual is None:
            diffs.append(f"  缺失: {key} (模板期望 {expected!r})")
            continue
        if actual.strip() != expected.strip():
            diffs.append(f"  不一致: {key} 当前 {actual!r} vs 模板 {expected!r}")
    for key in current:
        if key not in template:
            diffs.append(f"  模板未声明: {key} = {current[key]!r}")
    return diffs


def set_parameters(path: Path, values: dict[str, str]) -> None:
    """Replace active assignments once, preserving unrelated lines and comments."""
    pending = {k.upper(): str(v) for k, v in values.items()}
    out = []
    seen = set()
    for line in path.read_text().splitlines():
        active = re.split(r"[#!]", line, maxsplit=1)[0]
        parts = active.split(";")
        for part in parts:
            key = part.split("=", 1)[0].strip().upper() if "=" in part else None
            if key in pending:
                if key not in seen:
                    out.append(f"{key} = {pending[key]}")
                    seen.add(key)
            elif part.strip():
                out.append(part.strip() if len(parts) > 1 else line)
        if not active.strip():
            out.append(line)
    out.extend(f"{k} = {v}" for k, v in pending.items() if k not in seen)
    path.write_text("\n".join(out) + "\n")


def enable_collinear_spin(path: Path, poscar: Path) -> None:
    """Start with 1 muB/atom unless MAGMOM is supplied; retain it for DOS symmetry."""
    from ase.io import read
    parameters = parse(path)
    if parameters.get("LSORBIT", "").upper().startswith(("T", ".T")) or parameters.get("LNONCOLLINEAR", "").upper().startswith(("T", ".T")):
        raise ValueError("当前流程仅支持共线自旋，不能与 LSORBIT/LNONCOLLINEAR 混用")
    values = {"ISPIN": "2", "LORBIT": "11", "LMAXMIX": str(max(4, int(parameters.get("LMAXMIX", "4").split()[0])))}
    if not parameters.get("MAGMOM"):
        values["MAGMOM"] = f"{len(read(poscar, format='vasp'))}*1.0  # 初始猜测，可按原子调整"
    set_parameters(path, values)
