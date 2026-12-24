"""Project side of the native VESTA 2D Data Display export.

The capability itself lives in the base VESTA service; this wrapper keeps the
ELF layout rules of this project (config/elf_plot.json) under project control.
"""
import json
from pathlib import Path

LAYOUT_CONFIG = Path(__file__).resolve().parents[3]/'config/elf_plot.json'


def project_layout() -> dict:
    """Read the layout rules that this project confirmed for ELF images."""
    return json.loads(LAYOUT_CONFIG.read_text(encoding='utf-8'))['layout']


def export_slice(input_path, output_path, distance_angstrom, fractional_c, scale=4):
    # The base service owns the capability; it is imported where it exists.
    from vesta_mcp.elf_slice import export_slice as _export_slice
    return _export_slice(input_path, output_path, distance_angstrom, fractional_c, scale,
                         layout=project_layout())
