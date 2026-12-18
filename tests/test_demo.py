"""Examples, README output and packaging documentation stay in sync."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from dockergraph import __version__
from tests.support import ROOT, run_tool

EXAMPLES = ROOT / "examples"
EXPECTED_UNIT_TESTS = 365
EXAMPLE_FILES = [
    "broken/Dockerfile",
    "clean/.dockerignore",
    "clean/Dockerfile",
    "clean/app.py",
    "clean/requirements.txt",
    "issues/.env",
    "issues/Dockerfile",
    "issues/__pycache__/app.cpython-312.pyc",
    "issues/app.py",
    "issues/build.py",
    "issues/node_modules/left-pad.js",
    "issues/requirements.txt",
]

MIT_TEXT = (
    "MIT License\n"
    "\n"
    "Copyright (c) 2026 David Pluhařík\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy\n"
    'of this software and associated documentation files (the "Software"), to deal\n'
    "in the Software without restriction, including without limitation the rights\n"
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell\n"
    "copies of the Software, and to permit persons to whom the Software is\n"
    "furnished to do so, subject to the following conditions:\n"
    "\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n"
    "\n"
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR\n'
    "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,\n"
    "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE\n"
    "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER\n"
    "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,\n"
    "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\n"
    "SOFTWARE.\n"
)


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def example_bytes(directory: Path) -> Dict[str, bytes]:
    return {name: (directory / name).read_bytes() for name in EXAMPLE_FILES}


class DemoGeneratorTests(unittest.TestCase):
    def test_make_demo_check_passes(self):
        proc = run_tool("tools/make_demo.py", "--check")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout, "examples/ is up to date (12 files)\n")
        self.assertEqual(proc.stderr, "")

    def test_example_directory_shape(self):
        names = sorted(
            path.relative_to(EXAMPLES).as_posix() for path in EXAMPLES.rglob("*") if path.is_file()
        )
        self.assertEqual(names, EXAMPLE_FILES)
        directories = sorted(
            path.relative_to(EXAMPLES).as_posix() for path in EXAMPLES.rglob("*") if path.is_dir()
        )
        self.assertEqual(
            directories,
            ["broken", "clean", "issues", "issues/__pycache__", "issues/node_modules"],
        )

    def test_example_contents(self):
        clean = (EXAMPLES / "clean" / "Dockerfile").read_text(encoding="utf-8")
        issues = (EXAMPLES / "issues" / "Dockerfile").read_text(encoding="utf-8")
        broken = (EXAMPLES / "broken" / "Dockerfile").read_text(encoding="utf-8")
        self.assertTrue(clean.startswith("# syntax=docker/dockerfile:1\n"))
        self.assertIn("FROM python:3.12-slim AS builder", clean)
        self.assertIn("FROM python:3.12-slim AS runtime", clean)
        self.assertIn("USER 10001", clean)
        self.assertNotIn("latest", clean)
        self.assertNotIn("ADD ", clean)
        self.assertIn("FROM ubuntu:latest AS unused", issues)
        self.assertIn("ENV DATABASE_PASSWORD=hunter2", issues)
        self.assertIn("ARG REGISTRY_TOKEN=not-a-real-token", issues)
        self.assertIn("COPY . /src", issues)
        self.assertIn("USER root", issues)
        self.assertIn("ADD https://example.invalid/app.tar.gz /opt/", issues)
        self.assertIn("FROM builder AS builder", broken)
        self.assertIn("COPY --from=late /app /app", broken)
        self.assertIn("COPY --from=5 /app /app", broken)
        self.assertIn("FROBNICATE something", broken)

    def test_issue_fixtures_are_synthetic_and_small(self):
        env = (EXAMPLES / "issues" / ".env").read_text(encoding="utf-8")
        self.assertEqual(env, "DATABASE_PASSWORD=hunter2\n")
        bytecode = (EXAMPLES / "issues" / "__pycache__" / "app.cpython-312.pyc").read_text(
            encoding="utf-8"
        )
        self.assertIn("synthetic", bytecode)
        left_pad = (EXAMPLES / "issues" / "node_modules" / "left-pad.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("synthetic junk file", left_pad)

    def test_generator_writes_and_checks_temporary_directory(self):
        with tempfile.TemporaryDirectory(prefix="dockergraph-demo-test-") as tmp:
            out = Path(tmp) / "examples"
            proc = run_tool("tools/make_demo.py", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertEqual(proc.stdout, "wrote 12 files to {}\n".format(out))
            self.assertEqual(proc.stderr, "")
            self.assertEqual(example_bytes(out), example_bytes(EXAMPLES))
            check = run_tool("tools/make_demo.py", "--out", str(out), "--check")
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertEqual(check.stdout, "examples/ is up to date (12 files)\n")

    def test_generator_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="dockergraph-demo-a-") as first:
            with tempfile.TemporaryDirectory(prefix="dockergraph-demo-b-") as second:
                for directory in (first, second):
                    proc = run_tool("tools/make_demo.py", "--out", directory)
                    self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                    self.assertEqual(proc.stderr, "")
                self.assertEqual(example_bytes(Path(first)), example_bytes(Path(second)))

    def test_check_detects_missing_changed_or_extra_files(self):
        for case in (
            "missing_file",
            "missing_nested_file",
            "changed_file",
            "extra_file",
            "empty_directory",
        ):
            with self.subTest(case=case):
                with tempfile.TemporaryDirectory(prefix="dockergraph-demo-stale-") as tmp:
                    copy = Path(tmp) / "examples"
                    if case != "empty_directory":
                        copy.mkdir()
                        for name in EXAMPLE_FILES:
                            target = copy / name
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(str(EXAMPLES / name), str(target))
                    if case == "missing_file":
                        (copy / "issues" / "app.py").unlink()
                        wanted = "issues/app.py"
                    elif case == "missing_nested_file":
                        (copy / "issues" / ".env").unlink()
                        wanted = "issues/.env"
                    elif case == "changed_file":
                        path = copy / "clean" / "app.py"
                        path.write_text(
                            path.read_text(encoding="utf-8") + "# extra\n", encoding="utf-8"
                        )
                        wanted = "clean/app.py"
                    elif case == "extra_file":
                        (copy / "issues" / "extra.txt").write_text("x\n", encoding="utf-8")
                        wanted = "issues/extra.txt"
                    else:
                        wanted = None
                    proc = run_tool("tools/make_demo.py", "--out", str(copy), "--check")
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertEqual(proc.stderr, "")
                    self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))
                    if wanted is None:
                        self.assertIn("clean/Dockerfile", proc.stdout)
                    else:
                        self.assertIn(wanted, proc.stdout)

    def test_check_missing_directory_or_regular_file(self):
        with tempfile.TemporaryDirectory(prefix="dockergraph-demo-missing-") as tmp:
            missing = Path(tmp) / "examples-not-here"
            proc = run_tool("tools/make_demo.py", "--out", str(missing), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))
            regular = Path(tmp) / "file"
            regular.write_text("x", encoding="utf-8")
            proc = run_tool("tools/make_demo.py", "--out", str(regular), "--check")
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("examples/ is out of date: "))


class DocumentationTests(unittest.TestCase):
    def readme(self) -> str:
        return (ROOT / "README.md").read_text(encoding="utf-8")

    def test_check_readme_script_matches_current_output(self):
        proc = run_tool("scripts/check_readme.py")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "8 of 8 documented command blocks match real output\n")
        self.assertEqual(proc.stderr, "")

    def test_readme_documents_sections_and_behavior(self):
        text = normalized(self.readme())
        for phrase in (
            "# dockergraph",
            "## Purpose",
            "## Problem",
            "## Features",
            "## How it works",
            "## Requirements",
            "## Installation",
            "## Quick start",
            "## CLI reference",
            "## Finding codes",
            "## JSON output",
            "## Supported syntax",
            "## Security notes",
            "## Limitations",
            "## Development",
            "## License",
            "dockergraph check examples/clean/Dockerfile",
            "dockergraph inventory examples/clean/Dockerfile",
            "dockergraph graph examples/clean/Dockerfile",
            "dockergraph graph examples/issues/Dockerfile",
            "dockergraph stats examples/issues/Dockerfile",
            "dockergraph check examples/issues/Dockerfile",
            "dockergraph check examples/broken/Dockerfile",
            "--context DIR",
            "--json",
            "--version",
            "Python 3.9",
            "No third-party packages",
            "MIT",
            "0.1.0",
            "Deterministic",
            "Twelve finding codes",
            "unused-stage",
            "latest-tag",
            "add-instead-of-copy",
            "cache-busting-order",
            "secret-in-arg",
            "secret-in-env",
            "missing-user",
            "context-bloat",
            "missing-dockerignore",
            "duplicate-stage",
            "stage-order",
            "parse-error",
            "Exit codes",
            "Read-only and offline",
            "The checked-in test suite has {} tests.".format(EXPECTED_UNIT_TESTS),
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("@@" + "media", text)
        self.assertNotIn("TO" + "DO", text)

    def test_readme_console_blocks_are_only_the_checked_ones(self):
        text = self.readme()
        blocks = text.split("```console\n")[1:]
        self.assertEqual(len(blocks), 8)
        commands = [block.splitlines()[0] for block in blocks]
        self.assertEqual(
            commands,
            [
                "$ dockergraph check examples/clean/Dockerfile",
                "$ dockergraph inventory examples/clean/Dockerfile",
                "$ dockergraph graph examples/clean/Dockerfile",
                "$ dockergraph graph examples/issues/Dockerfile",
                "$ dockergraph stats examples/issues/Dockerfile",
                "$ dockergraph check examples/issues/Dockerfile",
                "$ dockergraph check examples/broken/Dockerfile",
                "$ dockergraph --version",
            ],
        )

    def test_readme_json_example_matches_cli(self):
        text = self.readme()
        parts = text.split("```json\n")
        blocks = [part.split("```")[0] for part in parts[1:]]
        self.assertEqual(len(blocks), 1)
        documented = json.loads(blocks[0])
        proc = run_tool("-m", "dockergraph", "--json", "check", "examples/clean/Dockerfile")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(json.loads(proc.stdout), documented)
        self.assertEqual(
            list(documented),
            ["tool", "version", "command", "dockerfile", "context", "findings", "summary"],
        )
        self.assertEqual(documented["tool"], "dockergraph")
        self.assertEqual(documented["command"], "check")
        self.assertEqual(documented["dockerfile"], "examples/clean/Dockerfile")
        self.assertEqual(documented["context"]["files"], 2)
        self.assertEqual(documented["findings"], [])
        self.assertEqual(documented["summary"], {"errors": 0, "warnings": 0, "total": 0})

    def test_changelog_is_current(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith("# Changelog\n\n## 0.1.0 — 2026-12-18\n\nInitial release.\n")
        )
        flat = normalized(text)
        for phrase in (
            "`dockergraph inventory DOCKERFILE`",
            "`dockergraph graph DOCKERFILE`",
            "`dockergraph check DOCKERFILE [--context DIR]`",
            "`dockergraph stats DOCKERFILE [--context DIR]`",
            "12 finding codes",
            "`--json`",
            "Exit codes: 0 clean or completed, 1 findings reported by `check`, 2 usage, I/O or parse errors for commands that require a parseable Dockerfile",
            "matrix for Python 3.9, 3.11, 3.13 and 3.14",
            "Python 3.9+, zero runtime dependencies, {} unit tests; MIT licensed.".format(
                EXPECTED_UNIT_TESTS
            ),
            "Read-only and offline",
        ):
            self.assertIn(phrase, flat, phrase)
        self.assertEqual(
            text.rstrip("\n").splitlines()[-1],
            "- Read-only and offline: reads the Dockerfile and context file metadata only, writes nothing, starts no subprocesses, never runs Docker and opens no sockets.",
        )

    def test_ci_workflow_shape(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for phrase in (
            'python-version: ["3.9", "3.11", "3.13", "3.14"]',
            "actions/checkout@v7",
            "actions/setup-python@v7",
            "python -m pip install -e .",
            "python -m unittest discover -s tests -t . -v",
            "dockergraph --version",
            "dockergraph inventory examples/clean/Dockerfile > /dev/null",
            "dockergraph --json inventory examples/clean/Dockerfile > /dev/null",
            "dockergraph inventory --json examples/clean/Dockerfile > /dev/null",
            "dockergraph check examples/clean/Dockerfile > /dev/null",
            "dockergraph --json check examples/clean/Dockerfile > /dev/null",
            "dockergraph graph examples/clean/Dockerfile > /dev/null",
            "dockergraph --json graph examples/clean/Dockerfile > /dev/null",
            "dockergraph stats examples/clean/Dockerfile > /dev/null",
            "dockergraph --json stats examples/issues/Dockerfile > /dev/null",
            "dockergraph check examples/issues/Dockerfile > /dev/null 2>&1",
            "dockergraph --json check examples/issues/Dockerfile > /dev/null 2>&1",
            "dockergraph check examples/broken/Dockerfile > /dev/null 2>&1",
            "dockergraph --json check examples/broken/Dockerfile > /dev/null 2>&1",
            "dockergraph graph examples/broken/Dockerfile > /dev/null 2>&1",
            "dockergraph check examples/missing/Dockerfile > /dev/null 2>&1",
            "test $? -eq 1",
            "test $? -eq 2",
            'python-version: "3.12"',
            "python tools/make_demo.py --check",
            "python scripts/check_readme.py",
            "ruff==0.17.7",
            "ruff check .",
            "ruff format --check .",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("pip install pytest", text)

    def test_publish_script_metadata(self):
        path = ROOT / "publish.sh"
        text = path.read_text(encoding="utf-8")
        for phrase in (
            'REPO="davidpluharik-wq/dockergraph"',
            "v0.1.0",
            "Offline Dockerfile stage-graph analyzer: unused build stages, cache-busting order, secrets in ARG/ENV and build-context bloat.",
            '"docker","dockerfile","container","linter","static-analysis","buildkit","security","cli"',
            "8 topics",
            "repository exists",
            "already exists",
            "set -euo pipefail",
            'gh release create "$TAG" --verify-tag',
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("git push --force", text)
        self.assertEqual(text.count('"names":'), 1)
        self.assertTrue(path.stat().st_mode & 0o111)
        proc = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class PackagingTests(unittest.TestCase):
    def pyproject(self) -> str:
        return (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_readme_is_shipped_as_project_readme(self):
        pyproject = self.pyproject()
        self.assertIn('readme = "README.md"', pyproject)
        self.assertIn('dockergraph = "dockergraph.cli:main"', pyproject)
        self.assertIn('license-files = ["LICENSE"]', pyproject)
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for phrase in (
            "include LICENSE",
            "include README.md",
            "include CHANGELOG.md",
            "include dockergraph/py.typed",
            "recursive-include tests *.py",
            "recursive-include scripts *.py",
            "recursive-include tools *.py",
        ):
            self.assertIn(phrase, manifest, phrase)
        for name in EXAMPLE_FILES:
            self.assertIn("include examples/" + name, manifest, name)
        self.assertNotIn("recursive-include examples", manifest)

    def test_pyproject_metadata(self):
        pyproject = self.pyproject()
        for phrase in (
            'name = "dockergraph"',
            'version = "0.1.0"',
            'requires-python = ">=3.9"',
            'license = "MIT"',
            "David Pluhařík",
            "https://github.com/davidpluharik-wq/dockergraph",
            "Offline Dockerfile stage-graph analyzer",
            "line-length = 100",
            'target-version = "py39"',
            'select = ["E", "F", "I", "B"]',
            'ignore = ["E501"]',
            'known-first-party = ["dockergraph"]',
            'dockergraph = ["py.typed"]',
            'packages = ["dockergraph"]',
            '"docker"',
            '"dockerfile"',
            '"container"',
            '"linter"',
            '"static-analysis"',
            '"buildkit"',
            '"security"',
            '"cli"',
        ):
            self.assertIn(phrase, pyproject, phrase)

    def test_no_runtime_dependencies_declared(self):
        pyproject = self.pyproject()
        self.assertNotIn("dependencies =", pyproject)
        self.assertNotIn("[project.optional-dependencies]", pyproject)

    def test_package_imports_only_stdlib(self):
        allowed = {
            "__future__",
            "argparse",
            "dataclasses",
            "dockergraph",
            "fnmatch",
            "json",
            "os",
            "pathlib",
            "posixpath",
            "re",
            "sys",
            "typing",
        }
        for path in sorted((ROOT / "dockergraph").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_package_module_list(self):
        names = sorted(path.name for path in (ROOT / "dockergraph").glob("*.py"))
        self.assertEqual(
            names,
            [
                "__init__.py",
                "__main__.py",
                "analyze.py",
                "cli.py",
                "context.py",
                "errors.py",
                "model.py",
                "parser.py",
                "render.py",
            ],
        )

    def test_tools_and_scripts_import_only_stdlib(self):
        allowed = {
            "__future__",
            "argparse",
            "pathlib",
            "subprocess",
            "sys",
            "typing",
        }
        for directory in ("tools", "scripts"):
            for path in sorted((ROOT / directory).glob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [alias.name.split(".")[0] for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        names = [node.module.split(".")[0]]
                    for name in names:
                        self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_tests_import_only_stdlib_or_package(self):
        allowed = {
            "__future__",
            "ast",
            "contextlib",
            "dockergraph",
            "io",
            "json",
            "os",
            "pathlib",
            "re",
            "shutil",
            "subprocess",
            "sys",
            "tempfile",
            "tests",
            "typing",
            "unittest",
        }
        for path in sorted((ROOT / "tests").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    self.assertIn(name, allowed, "{} imports {}".format(path.name, name))

    def test_version_is_consistent(self):
        self.assertEqual(__version__, "0.1.0")
        init = (ROOT / "dockergraph" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "0.1.0"', init)
        self.assertTrue((ROOT / "dockergraph" / "py.typed").is_file())
        self.assertEqual((ROOT / "dockergraph" / "py.typed").read_bytes(), b"")
        self.assertEqual((ROOT / "LICENSE").read_text(encoding="utf-8"), MIT_TEXT)


if __name__ == "__main__":
    unittest.main()
