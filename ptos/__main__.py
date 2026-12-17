"""CLI: python -m ptos serve [--port N] [--data DIR] | check"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from . import __version__
from .core import Context
from .server import build_router, serve


def default_data_dir() -> Path:
    env = os.environ.get("PTOS_DATA_DIR")
    if env:
        return Path(env)
    return Path.home() / ".personal-tools-os" / "data"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ptos", description="Personal Tools OS")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    serve_p = sub.add_parser("serve", help="Start the local web app (loopback only)")
    serve_p.add_argument("--port", type=int, default=8765)
    serve_p.add_argument("--data", default=None)
    check_p = sub.add_parser("check", help="Initialise modules and report status")
    check_p.add_argument("--data", default=None)
    args = parser.parse_args(argv)

    if args.command == "serve":
        serve(args.data or default_data_dir(), port=args.port)
        return 0
    if args.command == "check":
        ctx = Context(args.data or default_data_dir())
        router = build_router(ctx)
        print(f"Personal Tools OS {__version__}: {len(router.routes)} API routes, "
              f"data dir {ctx.data_dir}")
        ctx.close()
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
