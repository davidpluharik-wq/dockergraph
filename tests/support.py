"""Shared helpers for dockergraph tests."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Tuple, Union

from dockergraph.model import Dockerfile

ROOT = Path(__file__).resolve().parent.parent


def run_tool(*args: str, timeout: float = 25.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return run_tool("-m", "dockergraph", *args)


def invoke_cli(*args: str) -> Tuple[int, str, str]:
    from dockergraph.cli import main

    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(list(args))
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 1
    return code, stdout.getvalue(), stderr.getvalue()


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="dockergraph-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def write(self, name: str, text: Union[str, bytes]) -> str:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return str(path)

    def dockerfile(self, text: str, name: str = "Dockerfile") -> Dockerfile:
        from dockergraph.parser import parse_dockerfile_text

        return parse_dockerfile_text(text, name)
