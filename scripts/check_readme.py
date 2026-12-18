#!/usr/bin/env python3
"""Verify that every console block in README.md matches real output."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"


def console_blocks(text: str) -> List[str]:
    parts = text.split("```console\n")
    return [part.split("```")[0] for part in parts[1:]]


def run(*args: str, expect: int) -> str:
    proc = subprocess.run(
        [sys.executable, "-m", "dockergraph", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode != expect:
        raise SystemExit(
            "command exited {}, expected {}: dockergraph {}\n{}".format(
                proc.returncode, expect, " ".join(args), proc.stderr
            )
        )
    return proc.stdout


def expected_blocks() -> List[Tuple[str, str]]:
    specs = [
        (
            "clean-check",
            ("check", "examples/clean/Dockerfile"),
            0,
            "$ dockergraph check examples/clean/Dockerfile\n",
        ),
        (
            "clean-inventory",
            ("inventory", "examples/clean/Dockerfile"),
            0,
            "$ dockergraph inventory examples/clean/Dockerfile\n",
        ),
        (
            "clean-graph",
            ("graph", "examples/clean/Dockerfile"),
            0,
            "$ dockergraph graph examples/clean/Dockerfile\n",
        ),
        (
            "issues-graph",
            ("graph", "examples/issues/Dockerfile"),
            0,
            "$ dockergraph graph examples/issues/Dockerfile\n",
        ),
        (
            "issues-stats",
            ("stats", "examples/issues/Dockerfile"),
            0,
            "$ dockergraph stats examples/issues/Dockerfile\n",
        ),
        (
            "issues-check",
            ("check", "examples/issues/Dockerfile"),
            1,
            "$ dockergraph check examples/issues/Dockerfile\n",
        ),
        (
            "broken-check",
            ("check", "examples/broken/Dockerfile"),
            1,
            "$ dockergraph check examples/broken/Dockerfile\n",
        ),
        (
            "version",
            ("--version",),
            0,
            "$ dockergraph --version\n",
        ),
    ]
    return [(label, command + run(*args, expect=expect)) for label, args, expect, command in specs]


def _closest(blocks: List[str], wanted: str) -> str:
    def score(block: str) -> int:
        return len(set(block.splitlines()) & set(wanted.splitlines()))

    return max(blocks, key=score)


def main() -> int:
    documented = console_blocks(README.read_text(encoding="utf-8"))
    expected = expected_blocks()
    failures = 0
    checked = 0
    for label, wanted in expected:
        if wanted not in documented:
            failures += 1
            print("DRIFT  {}".format(label))
            closest = _closest(documented, wanted)
            for real, shown in zip(wanted.splitlines(), closest.splitlines()):
                if real != shown:
                    print("   real:   {}".format(real))
                    print("   README: {}".format(shown))
            continue
        checked += 1
    print("{} of {} documented command blocks match real output".format(checked, len(expected)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
