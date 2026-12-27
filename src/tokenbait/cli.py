"""Command line interface for tokenbait."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .injector import inject_tokens
from .scanner import load_manifest_tokens, scan_file
from .server import create_server

NO_MATCHES_MESSAGE = "No matches found"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tokenbait",
        description="Plant fake credentials in agent context files and detect when they leak.",
    )
    parser.add_argument("--version", action="version", version=f"tokenbait {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="command")

    inject = subparsers.add_parser("inject", help="Inject canary tokens into a JSON/YAML context file.")
    inject.add_argument("--context", required=True, type=Path, help="Source context file (.yaml/.yml/.json).")
    inject.add_argument("--count", type=int, default=1, help="Number of canary tokens to plant.")
    inject.add_argument("--out", required=True, type=Path, help="Destination file.")
    inject.add_argument("--seed", default=None, help="Optional seed for deterministic tokens.")
    inject.add_argument(
        "--format",
        dest="fmt",
        choices=("yaml", "json"),
        default=None,
        help="Override the output format (guessed from --out suffix otherwise).",
    )

    listen = subparsers.add_parser("listen", help="Run the local webhook handler.")
    listen.add_argument("--port", type=int, required=True, help="TCP port to bind.")
    listen.add_argument("--log", required=True, type=Path, help="JSONL file for alert records.")
    listen.add_argument("--manifest", type=Path, default=None, help="Manifest of known tokens.")
    listen.add_argument(
        "--token",
        action="append",
        default=[],
        metavar="TOKEN",
        help="Explicit known token (repeatable).",
    )
    listen.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")

    scan = subparsers.add_parser("scan", help="Lexically scan a file for manifest tokens.")
    scan.add_argument("--manifest", required=True, type=Path, help="Manifest declaring the tokens.")
    scan.add_argument("--input", required=True, type=Path, help="Text or log file to scan.")

    return parser


def _cmd_inject(args: argparse.Namespace) -> int:
    if args.count < 0:
        print("error: --count must be zero or greater", file=sys.stderr)
        return 2
    added = inject_tokens(args.context, args.count, args.out, seed=args.seed, fmt=args.fmt)
    print(f"Planted {len(added)} token(s) into {args.out}")
    for token in added:
        print(token)
    return 0


def _cmd_listen(args: argparse.Namespace) -> int:
    tokens: list[str] = list(args.token or [])
    if args.manifest is not None:
        tokens.extend(load_manifest_tokens(args.manifest))

    server = create_server(host=args.host, port=args.port, log_path=args.log, known_tokens=tokens)
    host, port = server.server_address[0], server.server_address[1]
    print(f"tokenbait listening on http://{host}:{port}/alert")
    print(f"logging alerts to {args.log} ({len(set(tokens))} known token(s))")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("shutting down")
    finally:
        server.server_close()
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    tokens = load_manifest_tokens(args.manifest)
    matches = scan_file(args.manifest, args.input)
    if not matches:
        print(NO_MATCHES_MESSAGE)
        return 1
    for token in matches:
        print(token)
    return 0


_HANDLERS = {
    "inject": _cmd_inject,
    "listen": _cmd_listen,
    "scan": _cmd_scan,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _HANDLERS[args.command]
    try:
        return handler(args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

