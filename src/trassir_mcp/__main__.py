"""CLI entrypoint for trassir-mcp."""

from __future__ import annotations

import argparse
from typing import Literal

from .server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="TRASSIR VMS MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="MCP transport to run (default: stdio)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for HTTP transport")
    parser.add_argument("--port", type=int, default=8000, help="Bind port for HTTP transport")
    args = parser.parse_args()

    server = create_server()
    transport: Literal["stdio", "streamable-http", "sse"] = args.transport
    if transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport=transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
