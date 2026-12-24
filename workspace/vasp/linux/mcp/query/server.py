"""Read-only VASP query MCP; uses the existing Matplotlib MCP SDK environment."""
import os
from pathlib import Path
import sys
from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'linux'), str(ROOT/'linux/vasp')]
from core import project, query, query_response as response

# Trusted process startup setting, not a path accepted from an Agent tool call.
if os.environ.get('VASP_QUERY_WORKSPACES_ROOT'):
    project.WORKSPACES_ROOT = Path(os.environ['VASP_QUERY_WORKSPACES_ROOT']).resolve()
mcp = FastMCP('vasp-query')


@mcp.tool()
def vasp_query_queue(detail: bool = False, limit: int = 20, offset: int = 0) -> dict:
    """Check whether the connected server account has PBS jobs running/queued NOW. One live read-only qstat snapshot, across all its projects; no project or run needed. Excludes other users and non-PBS processes. A failed query is unknown, never 'no jobs'. Does not submit/cancel/write. Default summary, 20 jobs/page, max 100; counts cover ALL jobs. Use detail=true for resources and next_offset for more."""
    response.options(detail,limit,offset)
    return response.present('queue',query.get_queue(),detail,limit,offset)


@mcp.tool()
def vasp_query_projects(detail: bool = False, limit: int = 20, offset: int = 0) -> dict:
    """List local projects. Read-only, no connection to PBS. Default summary; lists default to 20 items, max 100. Use pagination next_offset to continue, detail=true for diagnostics."""
    response.options(detail,limit,offset)
    return response.present('projects',query.list_projects(),detail,limit,offset)


@mcp.tool()
def vasp_query_runs(project_id: str, stage: str | None = None, component: str | None = None, detail: bool = False, limit: int = 20, offset: int = 0) -> dict:
    """List local runs; CHGDIFF/COHP branches retain distinct identities. No job actions. Default summary, 20 runs/page, max 100. Follow pagination.next_offset; detail=true for full fields."""
    response.options(detail,limit,offset)
    return response.present('runs',query.list_runs(project_id, stage, component),detail,limit,offset)


@mcp.tool()
def vasp_query_run(project_id: str, stage: str, run_id: str,
                   component: str | None = None, refresh_remote: bool = False, detail: bool = False, limit: int = 20, offset: int = 0) -> dict:
    """Read one explicit run-NNN. Specify CHGDIFF/COHP component. Remote refresh is optional and read-only; failure returns unknown with warnings, never submits or writes records. Default summary keeps identity, freshness, convergence, warnings and progress, omits raw remote text and file inventory. Use detail=true for diagnostics, results tool for files. Lists paginated (20 default, max 100)."""
    response.options(detail,limit,offset)
    return response.present('run',query.get_run(project_id, stage, run_id, component, refresh_remote),detail,limit,offset)


@mcp.tool()
def vasp_query_results(project_id: str, stage: str, run_id: str,
                       component: str | None = None, detail: bool = False, limit: int = 20, offset: int = 0) -> dict:
    """List local result paths, missing files and actions eligible by files; does not run those actions or claim scientific validation. Default summary, collections paginated separately with the same offset/limit (20 default, max 100). Follow each next_offset; detail=true restores full item fields."""
    response.options(detail,limit,offset)
    return response.present('results',query.list_results(project_id, stage, run_id, component),detail,limit,offset)


if __name__ == '__main__': mcp.run(transport='stdio')
