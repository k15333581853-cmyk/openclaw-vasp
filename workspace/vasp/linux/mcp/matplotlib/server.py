"""Launch the existing generic Matplotlib MCP plus the project tool extension."""
import os
from pathlib import Path
import runpy

root=Path(__file__).resolve().parents[3]
base=Path(os.environ.get('MATPLOTLIB_MCP_BASE_SERVER',str(root/'linux/mcp/matplotlib/generic/server.py')))
if not base.is_file():raise FileNotFoundError('设置 MATPLOTLIB_MCP_BASE_SERVER 指向已安装的通用服务')
os.environ['VASP_TOOLS_ROOT']=str(root)
runpy.run_path(str(base),run_name='__main__')
