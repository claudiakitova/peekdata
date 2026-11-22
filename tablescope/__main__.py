"""Run: python -m tablescope FILE [FILE ...]"""
import argparse
import sys

from .server import serve
from .workspace import Workspace, WorkspaceError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tablescope", description="Explore data files in your browser.")
    parser.add_argument("files", nargs="+", help="SQLite databases, CSV, TSV, JSON or Excel files")
    parser.add_argument("--port", type=int, default=8765, help="port for the local page (default 8765; 0 picks a free one)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    args = parser.parse_args(argv)
    workspace = Workspace()
    for path in args.files:
        try:
            tables = workspace.add(path)
            print(f"{path}: {', '.join(tables) or 'no tables'}")
        except WorkspaceError as error:
            print(error, file=sys.stderr)
    if not workspace.sources:
        sys.exit("nothing to show")
    serve(workspace, args.port, not args.no_browser)


if __name__ == "__main__":
    main()
