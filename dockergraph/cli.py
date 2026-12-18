"""Command line interface for dockergraph."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional, Sequence

from dockergraph import __version__
from dockergraph.analyze import (
    build_report,
    default_context,
    load_valid_dockerfile,
)
from dockergraph.errors import DockergraphError
from dockergraph.parser import parse_dockerfile
from dockergraph.render import (
    check_to_dict,
    graph_to_dict,
    inventory_to_dict,
    render_check,
    render_graph,
    render_inventory,
    render_stats,
    stats_to_dict,
)


class CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        sys.stderr.write("dockergraph: {}\n".format(message))
        raise SystemExit(2)


def dump_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2) + "\n")


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit JSON instead of text",
    )


def _common_parent() -> CliParser:
    parent = CliParser(add_help=False)
    _add_common(parent)
    return parent


def _add_dockerfile(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("dockerfile", metavar="DOCKERFILE", help="Dockerfile to read")
    parser.add_argument(
        "--context",
        metavar="DIR",
        default=None,
        help="build context directory (default: the directory containing DOCKERFILE)",
    )


def build_parser() -> CliParser:
    parser = CliParser(
        prog="dockergraph",
        description=(
            "Offline Dockerfile stage-graph analyzer: unused build stages, cache-busting "
            "order, secrets in ARG/ENV and build-context bloat."
        ),
    )
    parser.add_argument("--version", action="version", version="dockergraph {}".format(__version__))
    _add_common(parser)
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    inventory = subparsers.add_parser(
        "inventory",
        parents=[_common_parent()],
        help="print global ARGs and stages with their instructions",
        description=(
            "Print global ARGs, stages and every instruction in file order. Exits 2 if "
            "the Dockerfile cannot be read or parsed."
        ),
    )
    _add_dockerfile(inventory)
    inventory.set_defaults(func=cmd_inventory)

    check = subparsers.add_parser(
        "check",
        parents=[_common_parent()],
        help="report graph, cache, secret, USER and context findings",
        description=(
            "Print one line per finding and exit 1 when any finding is reported "
            "(including parse errors), 0 when clean."
        ),
    )
    _add_dockerfile(check)
    check.set_defaults(func=cmd_check)

    graph = subparsers.add_parser(
        "graph",
        parents=[_common_parent()],
        help="show the stage graph, reachable stages and unused stages",
        description=(
            "Print the final stage, reachable and unused stages and every resolved "
            "stage-to-stage dependency. Exits 2 if the Dockerfile cannot be read or parsed."
        ),
    )
    _add_dockerfile(graph)
    graph.set_defaults(func=cmd_graph)

    stats = subparsers.add_parser(
        "stats",
        parents=[_common_parent()],
        help="print Dockerfile, finding and context counts",
        description=(
            "Print line, stage, instruction, dependency, finding and build-context counts. "
            "Exits 2 if the Dockerfile cannot be read or parsed."
        ),
    )
    _add_dockerfile(stats)
    stats.set_defaults(func=cmd_stats)

    return parser


def _context_path(args: argparse.Namespace) -> str:
    if args.context is not None:
        return str(args.context)
    return default_context(args.dockerfile)


def cmd_inventory(args: argparse.Namespace) -> int:
    dockerfile = load_valid_dockerfile(args.dockerfile)
    report = build_report(dockerfile, _context_path(args), scan_context=False)
    if getattr(args, "json", False):
        dump_json(inventory_to_dict(report))
    else:
        sys.stdout.write(render_inventory(report))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    dockerfile = parse_dockerfile(args.dockerfile)
    report = build_report(dockerfile, _context_path(args))
    if getattr(args, "json", False):
        dump_json(check_to_dict(report))
    else:
        sys.stdout.write(render_check(report))
    return 0 if not report.findings else 1


def cmd_graph(args: argparse.Namespace) -> int:
    dockerfile = load_valid_dockerfile(args.dockerfile)
    report = build_report(dockerfile, _context_path(args), scan_context=False)
    if getattr(args, "json", False):
        dump_json(graph_to_dict(report))
    else:
        sys.stdout.write(render_graph(report))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    dockerfile = load_valid_dockerfile(args.dockerfile)
    report = build_report(dockerfile, _context_path(args))
    if getattr(args, "json", False):
        dump_json(stats_to_dict(report))
    else:
        sys.stdout.write(render_stats(report))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "command", None):
        parser.error("a command is required (inventory, check, graph, stats)")
    try:
        return int(args.func(args))
    except DockergraphError as exc:
        sys.stderr.write("dockergraph: {}\n".format(exc))
        return 2
