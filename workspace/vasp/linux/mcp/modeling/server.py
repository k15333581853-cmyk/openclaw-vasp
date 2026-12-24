"""Linux structure modeling MCP. No VASP submission or parameter mutation."""
from pathlib import Path
import os
import json
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import Image
from mcp.types import TextContent
import sys
from fastmcp import FastMCP

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'vasp'))
from core.modeling import Library

mcp = FastMCP('structure-modeling')
library = Library()


@mcp.tool()
def structure_library_search(query: str = '', limit: int = 20) -> dict:
    """Search reference structures AND project models by name/composition/source. Does not query MP. New outputs live in project workspaces/00_models/<material>/run-NNN/."""
    return library.search(query, limit)


@mcp.tool()
def structure_get(structure_id: str) -> dict:
    """Verify stored hashes and return model paths, provenance and checks; atom IDs are 1-based."""
    return library.get(structure_id)


@mcp.tool()
def structure_import(source_path: str, name: str, state: str = 'initial_model') -> dict:
    """Import an explicit local CIF/POSCAR into a NEW project workspaces/00_models/<material>/run-NNN/; name should be a material label such as Mn-demo; never changes source. State: initial_model/optimized_unverified/published_structure; declaration is not scientific verification. This is FINAL publication, not a scratch/check tool. Generate/check draft geometry before calling. Standard molecules must use structure_create_molecule, not handwritten trial CIFs. Identical name/content/state reuses an existing model."""
    return library.import_file(source_path, name, state)


@mcp.tool()
def structure_create_molecule(molecule_name: str, cell_angstrom: list[float], name: str) -> dict:
    """Build a standard molecule using ASE's molecular geometry database (e.g. molecule_name='H2O', name='H2O-molecule'). Checks geometry BEFORE publishing one run, no handwritten trial CIFs. Requires explicit box lengths Å; does not optimize or establish energy convergence. Identical repeats reuse the existing model. For unsupported molecules, prepare and check a draft outside formal model runs; never repeatedly import trial coordinates."""
    return library.create_molecule(molecule_name, cell_angstrom, name)


@mcp.tool()
def structure_create_atom(element: str, cell_angstrom: list[float], name: str) -> dict:
    """Create one atom centered in an explicitly sized orthorhombic periodic box, saved in project workspaces/00_models/<name>/run-NNN/; use material name such as Pd-atom. Requires three lengths in Å; does not select spin or calculate energy."""
    return library.isolated_atom(element, cell_angstrom, name)


@mcp.tool()
def structure_transform(structure_id: str, operation: str, name: str,
                        repeats: list[int] | None = None, atom_ids: list[int] | None = None,
                        element: str | None = None, symprec: float = 0.01) -> dict:
    """Create NEW model in project workspaces/00_models/<material>/run-NNN/. name is a material label such as Mn-demo (no path); repeated names allocate the next run. Source is copied to input/source.POSCAR. Never puts new results into the reference collection. Operations: supercell (3 positive repeats), substitute (1-based atom_ids + element), vacancy (atom_ids), primitive or conventional (symprec Å). Inspect source sites.json/POSCAR before choosing atoms. Cell standardization may reorder atoms. Rejects disordered structures; never relaxes or overwrites."""
    return library.transform(structure_id, operation, name, repeats, atom_ids, element, symprec)


@mcp.tool()
def materials_project_search(formula: str, limit: int = 10) -> dict:
    """Query MP candidates by formula. Requires server MP_API_KEY. Return candidates for explicit phase/ID selection; do not assume unique structure."""
    try:
        return library.mp_search(formula, limit)
    except ValueError:
        return {'status': 'error', 'message': 'MP 参数、密钥配置、响应或结构无效；未发布结构。'}
    except Exception:
        return {'status': 'error', 'message': 'MP 查询失败，请检查网络、凭据和 API 兼容性；未返回有效候选。'}


@mcp.tool()
def materials_project_fetch(material_id: str, name: str, preview_id: str | None = None,
                            user_confirmed: bool = False) -> dict:
    """Save ONE MP structure only AFTER showing fresh preview and receiving a subsequent explicit user choice. Pass matching preview_id returned by materials_project_preview and user_confirmed=True ONLY after that choice. Initial requests such as 'download graphene' are NOT a choice. Without both, returns needs_selection and creates no model. Never batch-fetch candidates. Outputs go to workspaces/00_models/<name>/run-NNN/. Repeating a completed preview choice returns existing model."""
    try:
        return library.mp_fetch(material_id, name, preview_id, user_confirmed)
    except ValueError:
        return {'status': 'needs_selection', 'model_created': False, 'message': '预览、选择或结构校验未通过，请重新预览并让用户明确选择；未发布模型。'}
    except Exception:
        return {'status': 'error', 'message': 'MP 获取或结构导出失败；请先查询状态，不要盲目重复。'}


@mcp.tool()
def materials_project_preview(material_id: str) -> ToolResult:
    """Preview ONE current MP candidate for user selection. Retrieves structure data and generates a fresh periodic-neighbor image ONLY: no CIF/POSCAR export, no model run. Use before fetch when candidate choice is ambiguous. Deliver the returned mediaUrl as a USER-VISIBLE attachment in the final reply (standalone MEDIA:absolute-path line for Control UI, not a code block). MCP image content is only vision input and may be omitted in history; it is not attachment delivery. Display returned preview path; NEVER use archived/deleted model images as candidate previews."""
    try:
        result = library.mp_preview(material_id)
        return ToolResult(content=[TextContent(type='text', text=json.dumps(result, ensure_ascii=False)),
                                   Image(path=result['preview']).to_image_content()],
                          structured_content=result)
    except Exception:
        return ToolResult(content=[TextContent(type='text', text='候选预览失败；未导出 CIF、未建立模型。不得用归档旧图冒充。')], is_error=True)


@mcp.tool()
def structure_preview(structure_id: str, redraw: bool = False) -> ToolResult:
    """Verify a CURRENT structure ID and return its existing output/preview.png without drawing or creating cache files. Render only if missing, or if the user explicitly requested redrawing (redraw=True). Report preview_reused/preview_generated accurately. No model/CIF creation; no archive lookup. Deliver returned mediaUrl in final reply as image attachment (Control UI: standalone MEDIA:absolute-path line, outside code fences); image tool blocks alone do not persist as user attachments. Missing/deleted ID must be reported missing, never reconstructed from chat history or backups."""
    result = library.structure_preview(structure_id, redraw=redraw)
    return ToolResult(content=[TextContent(type='text', text=json.dumps(result, ensure_ascii=False)),
                               Image(path=result['preview']).to_image_content()],
                      structured_content=result)


if __name__ == '__main__':
    mcp.run(transport='stdio')
