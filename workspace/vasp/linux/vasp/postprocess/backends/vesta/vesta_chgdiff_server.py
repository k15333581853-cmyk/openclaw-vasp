"""Project MCP extension; leaves the installed VESTA server unchanged."""
from vesta_mcp.server import mcp
from vesta_chgdiff_runner import export_density


@mcp.tool()
def vesta_chgdiff_plot(input_path: str, output_path: str, library_path: str,
                       profile_path: str, scale: int = 6) -> dict:
    """Export charge-density-difference isosurfaces with native VESTA yellow/cyan display."""
    return export_density(input_path,output_path,library_path,profile_path,scale)


if __name__=='__main__':mcp.run(transport='stdio')
