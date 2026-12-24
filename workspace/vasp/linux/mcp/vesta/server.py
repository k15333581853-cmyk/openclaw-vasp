"""VESTA MCP source entry point; use the installed VESTA Python environment."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vesta_mcp.server import main

if __name__ == '__main__':
    main()
