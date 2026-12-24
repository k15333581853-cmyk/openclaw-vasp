"""Bounded diagnosis/result-analysis MCP. No submission, cancellation or deletion."""
import os
from pathlib import Path
import sys
from fastmcp import FastMCP

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'linux'),str(ROOT/'linux/vasp')]
from core import project
from postprocess.operations import execute, capabilities

# Trusted startup configuration, never a tool argument.
if os.environ.get('VASP_ANALYSIS_WORKSPACES_ROOT'):
    project.WORKSPACES_ROOT=Path(os.environ['VASP_ANALYSIS_WORKSPACES_ROOT']).resolve()
mcp=FastMCP('vasp-analysis')


@mcp.tool()
def vasp_analysis_capabilities() -> dict:
    """List the bounded analysis tools and their side effects; no files are written."""
    return capabilities()


@mcp.tool()
def vasp_check_structure(project_id: str, stage: str, run_id: str,
                         component: str | None = None, structure_role: str = 'input') -> dict:
    """Read-only VASP5 geometry, 1-based atom IDs and hash check. Input uses input/POSCAR; relaxed uses output/CONTCAR. No guessing or bond claims."""
    return execute('check_structure',project_id,stage,run_id,component,structure_role=structure_role)


@mcp.tool()
def vasp_check_results(project_id: str, stage: str, run_id: str,
                       component: str | None = None) -> dict:
    """Read-only local file inventory and separate calculation/workflow/plot status. Historical records are not live confirmation or scientific validation."""
    return execute('check_results',project_id,stage,run_id,component)


@mcp.tool()
def vasp_analyze_bader(project_id: str, run_id: str, groups: list[dict] | None = None) -> dict:
    """Analyze existing ACF/ZVAL. Always retain all-element base statistics. Optional groups: name, atoms (1-based string/list), elements, center_atoms, center_elements, cutoff_angstrom OR nearest_count. Creates analysis-NNN and logs; never runs Bader/VASP. Periodic proximity does not establish bonds."""
    return execute('analyze_bader',project_id,'bader',run_id,groups=groups)


@mcp.tool()
def vasp_extract_dos(project_id: str, run_id: str, requests: list[dict]) -> dict:
    """Extract completed remote DOS using VASPKIT and automatically plot, preserving old batches. requests=[{task:'115',selections:[{atoms:'Pd',orbitals:'d'},{atoms:'C',orbitals:'p'}]}]. 111/113 take no selections; 114 takes one atom group; 115 takes orbital groups. Case-insensitive elements/orbitals. Checks actual DOS POSCAR and live remote completion. No job submission."""
    return execute('extract_dos',project_id,'dos',run_id,requests=requests)


@mcp.tool()
def vasp_extract_band(project_id: str, run_id: str) -> dict:
    """Extract completed remote Band with VASPKIT 211 into a fresh batch. Does not automatically plot; use the returned batch name with vasp_analysis_plot_band. No VASP submission."""
    return execute('extract_band',project_id,'band',run_id)


@mcp.tool()
def vasp_analysis_plot_dos(project_id: str, run_id: str, export_id: str,
                           energy_range: list[float] | None = None) -> dict:
    """Redraw one explicit existing DOS export via the original Matplotlib MCP; new sequential plot folder, old plots retained. Optional energy_range=[-3,3] eV."""
    return execute('plot_dos',project_id,'dos',run_id,export_id=export_id,
                   plot_options={'energy_range':energy_range} if energy_range is not None else {})


@mcp.tool()
def vasp_analysis_plot_band(project_id: str, run_id: str, export_id: str,
                            energy_range: list[float] | None = None) -> dict:
    """Redraw one explicit existing Band batch through the original Matplotlib MCP. No extraction or calculation; keeps native data and old plots."""
    return execute('plot_band',project_id,'band',run_id,export_id=export_id,
                   plot_options={'energy_range':energy_range} if energy_range is not None else {})


@mcp.tool()
def vasp_analysis_plot_cohp(project_id: str, run_id: str) -> dict:
    """Redraw existing 03_cohp COHPCAR/ICOHPLIST via original Matplotlib MCP; keep recorded atom pairs/energy range. No LOBSTER/VASP execution."""
    return execute('plot_cohp',project_id,'cohp',run_id,'03_cohp')


@mcp.tool()
def vasp_analysis_plot_elf(project_id: str, run_id: str) -> dict:
    """Render existing ELF with the original native VESTA pipeline/config; preserve its validated layout. No calculation."""
    return execute('plot_elf',project_id,'elf',run_id)


@mcp.tool()
def vasp_analysis_plot_chgdiff(project_id: str, run_id: str) -> dict:
    """Render existing combined charge difference via original native VESTA pipeline. No recomputation of combined/substrate/adsorbate."""
    return execute('plot_chgdiff',project_id,'chgdiff',run_id,'combined')


if __name__=='__main__':mcp.run(transport='stdio')
