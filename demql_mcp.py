"""Launcher for the DEMql MCP server. Works from any folder:

  python /full/path/to/DEMql/demql_mcp.py --backend databricks --context hub=github:org/repo/docs

Relative paths in the arguments are resolved against this repo's folder.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from harness.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    main()
