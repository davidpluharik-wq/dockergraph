"""Rendering tests for text and JSON output shapes."""

from __future__ import annotations

import json
import unittest

from dockergraph.analyze import build_report, format_bytes, plural
from dockergraph.model import ContextReport
from dockergraph.parser import parse_dockerfile_text
from dockergraph.render import (
    check_to_dict,
    context_to_dict,
    graph_to_dict,
    inventory_to_dict,
    render_check,
    render_graph,
    render_inventory,
    render_stats,
    stats_to_dict,
)
from tests.support import ROOT

CLEAN = (
    "FROM python:3.12-slim AS builder\n"
    "WORKDIR /src\n"
    "COPY requirements.txt .\n"
    "RUN pip install -r requirements.txt\n"
    "FROM python:3.12-slim AS runtime\n"
    "COPY --from=builder /install /install\n"
    "USER 10001\n"
)

ISSUES = (
    "ARG REGISTRY_TOKEN=not-a-real-token\n"
    "FROM ubuntu:latest AS unused\n"
    "RUN echo unused\n"
    "FROM ubuntu:latest AS build\n"
    "ENV DATABASE_PASSWORD=hunter2\n"
    "COPY . /src\n"
    "RUN pip install -r /src/requirements.txt\n"
    "USER root\n"
    "CMD python /src/app.py\n"
)

MISSING = "no-such-context-directory"


def report_for(text, context_path=MISSING):
    return build_report(parse_dockerfile_text(text, "Dockerfile"), context_path)


class HelperTests(unittest.TestCase):
    def test_plural(self):
        self.assertEqual(plural(0, "stage"), "0 stages")
        self.assertEqual(plural(1, "stage"), "1 stage")
        self.assertEqual(plural(2, "stage"), "2 stages")
        self.assertEqual(plural(2, "entry", "entries"), "2 entries")

    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 bytes")
        self.assertEqual(format_bytes(1), "1 byte")
        self.assertEqual(format_bytes(784), "784 bytes")


class ContextDictTests(unittest.TestCase):
    def test_none_context(self):
        self.assertIsNone(context_to_dict(None))

    def test_context_dict_keys_and_values(self):
        context = ContextReport(
            path="ctx",
            files=3,
            file_bytes=100,
            ignored_files=1,
            ignored_bytes=10,
            referenced_files=2,
            referenced_bytes=90,
            unreferenced_files=1,
            unreferenced_bytes=20,
            junk_files=1,
            junk_bytes=5,
            junk=("node_modules/x.js",),
            has_dockerignore=True,
        )
        data = context_to_dict(context)
        self.assertEqual(
            list(data),
            [
                "path",
                "files",
                "bytes",
                "ignored_files",
                "ignored_bytes",
                "referenced_files",
                "referenced_bytes",
                "unreferenced_files",
                "unreferenced_bytes",
                "junk_files",
                "junk_bytes",
            ],
        )
        self.assertEqual(data["path"], "ctx")
        self.assertEqual(data["files"], 3)
        self.assertEqual(data["bytes"], 100)
        self.assertEqual(data["ignored_files"], 1)
        self.assertEqual(data["ignored_bytes"], 10)
        self.assertEqual(data["referenced_files"], 2)
        self.assertEqual(data["referenced_bytes"], 90)
        self.assertEqual(data["unreferenced_files"], 1)
        self.assertEqual(data["unreferenced_bytes"], 20)
        self.assertEqual(data["junk_files"], 1)
        self.assertEqual(data["junk_bytes"], 5)
        self.assertNotIn("junk", data)


class InventoryRenderTests(unittest.TestCase):
    def test_text_shape(self):
        report = report_for(CLEAN)
        text = render_inventory(report)
        self.assertTrue(
            text.startswith("Dockerfile: Dockerfile\nLines: 7\nGlobal args: 0\nStages: 2\n")
        )
        self.assertIn(
            "\nStage 0: builder (base python:3.12-slim, line 1)\n"
            "  - WORKDIR /src (line 2)\n"
            "  - COPY requirements.txt . (line 3)\n"
            "  - RUN pip install -r requirements.txt (line 4)\n",
            text,
        )
        self.assertIn(
            "\nStage 1: runtime (base python:3.12-slim, line 5)\n"
            "  - COPY --from=builder /install /install (line 6)\n"
            "  - USER 10001 (line 7)\n",
            text,
        )
        self.assertTrue(text.endswith("\n"))

    def test_text_global_args_and_platform(self):
        text = render_inventory(
            report_for(
                "ARG BASE=alpine:3.19\n"
                "ARG DEBUG\n"
                "FROM --platform=linux/amd64 $BASE AS app\n"
                "USER 10001\n"
            )
        )
        self.assertIn("Global args: 2\n", text)
        self.assertIn("- ARG BASE=alpine:3.19 (line 1)\n", text)
        self.assertIn("- ARG DEBUG (line 2)\n", text)
        self.assertIn("Stage 0: app (base $BASE, platform linux/amd64, line 3)\n", text)

    def test_text_unnamed_stage_and_no_instructions(self):
        text = render_inventory(report_for("FROM alpine:3.19\n"))
        self.assertIn("\nStage 0: (unnamed) (base alpine:3.19, line 1)\n", text)
        self.assertNotIn("  - ", text)

    def test_text_crlf_and_trailing_newline(self):
        text = render_inventory(report_for("FROM alpine:3.19\nUSER 10001"))
        self.assertEqual(text.count("\n"), len(text.splitlines()))
        self.assertTrue(text.endswith("\n"))

    def test_json_shape(self):
        data = inventory_to_dict(report_for(CLEAN))
        self.assertEqual(
            list(data),
            ["tool", "version", "command", "dockerfile", "lines", "global_args", "stages"],
        )
        self.assertEqual(data["tool"], "dockergraph")
        self.assertEqual(data["version"], "0.1.0")
        self.assertEqual(data["command"], "inventory")
        self.assertEqual(data["dockerfile"], "Dockerfile")
        self.assertEqual(data["lines"], 7)
        self.assertEqual(data["global_args"], [])
        self.assertEqual(len(data["stages"]), 2)
        stage = data["stages"][0]
        self.assertEqual(
            list(stage),
            ["index", "name", "base", "line", "platform", "instructions"],
        )
        self.assertEqual(stage["index"], 0)
        self.assertEqual(stage["name"], "builder")
        self.assertEqual(stage["base"], "python:3.12-slim")
        self.assertEqual(stage["line"], 1)
        self.assertIsNone(stage["platform"])
        instruction = stage["instructions"][2]
        self.assertEqual(
            list(instruction),
            ["line", "keyword", "flags", "arguments", "text"],
        )
        self.assertEqual(instruction["line"], 4)
        self.assertEqual(instruction["keyword"], "RUN")
        self.assertEqual(instruction["flags"], [])
        self.assertEqual(instruction["arguments"], "pip install -r requirements.txt")
        self.assertEqual(instruction["text"], "RUN pip install -r requirements.txt")

    def test_json_global_args_and_flags(self):
        data = inventory_to_dict(
            report_for(
                "ARG BASE=alpine:3.19\nARG DEBUG\nFROM $BASE AS app\n"
                "COPY --from=other --link /a /b\nUSER 10001\n"
            )
        )
        self.assertEqual(
            data["global_args"],
            [
                {"name": "BASE", "default": "alpine:3.19", "line": 1},
                {"name": "DEBUG", "default": None, "line": 2},
            ],
        )
        instruction = data["stages"][0]["instructions"][0]
        self.assertEqual(instruction["flags"], ["--from=other", "--link"])
        self.assertEqual(instruction["text"], "COPY --from=other --link /a /b")

    def test_json_is_serializable(self):
        data = inventory_to_dict(report_for(CLEAN))
        self.assertEqual(json.loads(json.dumps(data)), data)


class GraphRenderTests(unittest.TestCase):
    def test_text_shape(self):
        text = render_graph(report_for(CLEAN))
        self.assertEqual(
            text,
            "Stage graph: Dockerfile\n"
            "\n"
            "Final stage: 1 (runtime, line 5)\n"
            "Reachable stages: 2 of 2\n"
            "Unused stages: none\n"
            "\n"
            "Dependencies:\n"
            "- stage 1 -> stage 0 via --from=builder (line 6)\n",
        )

    def test_text_with_unused_and_no_dependencies(self):
        text = render_graph(
            report_for("FROM alpine:3.19 AS unused\nFROM alpine:3.19\nUSER 10001\n")
        )
        self.assertIn("Final stage: 1 ((unnamed), line 2)\n", text)
        self.assertIn("Reachable stages: 1 of 2\n", text)
        self.assertIn("Unused stages: 0\n", text)
        self.assertTrue(text.endswith("Dependencies:\nnone\n"))

    def test_text_dependency_variants(self):
        text = render_graph(
            report_for(
                "FROM alpine:3.19 AS base\n"
                "FROM base AS app\n"
                "COPY --from=base /a /b\n"
                "RUN --mount=type=cache,from=0,target=/c echo hi\n"
                "USER 10001\n"
            )
        )
        self.assertIn("- stage 1 -> stage 0 via FROM base (line 2)\n", text)
        self.assertIn("- stage 1 -> stage 0 via --from=base (line 3)\n", text)
        self.assertIn("- stage 1 -> stage 0 via --mount from=0 (line 4)\n", text)

    def test_text_empty_dockerfile(self):
        text = render_graph(report_for(""))
        self.assertIn("Final stage: none\n", text)
        self.assertIn("Reachable stages: 0 of 0\n", text)
        self.assertIn("Unused stages: none\n", text)
        self.assertIn("Dependencies:\nnone\n", text)

    def test_json_shape(self):
        data = graph_to_dict(report_for(CLEAN))
        self.assertEqual(
            list(data),
            [
                "tool",
                "version",
                "command",
                "dockerfile",
                "final",
                "reachable",
                "unused",
                "stages",
                "dependencies",
            ],
        )
        self.assertEqual(data["command"], "graph")
        self.assertEqual(data["final"], {"index": 1, "name": "runtime", "line": 5})
        self.assertEqual(data["reachable"], [0, 1])
        self.assertEqual(data["unused"], [])
        self.assertEqual(
            data["dependencies"],
            [
                {
                    "stage": 1,
                    "target": 0,
                    "kind": "copy",
                    "reference": "builder",
                    "line": 6,
                }
            ],
        )

    def test_json_used_flags_and_unused(self):
        data = graph_to_dict(
            report_for("FROM alpine:3.19 AS unused\nFROM alpine:3.19 AS app\nUSER 10001\n")
        )
        self.assertEqual(
            data["stages"],
            [
                {
                    "index": 0,
                    "name": "unused",
                    "base": "alpine:3.19",
                    "line": 1,
                    "used": False,
                },
                {
                    "index": 1,
                    "name": "app",
                    "base": "alpine:3.19",
                    "line": 2,
                    "used": True,
                },
            ],
        )
        self.assertEqual(data["unused"], [0])

    def test_json_empty_dockerfile(self):
        data = graph_to_dict(report_for(""))
        self.assertIsNone(data["final"])
        self.assertEqual(data["reachable"], [])
        self.assertEqual(data["unused"], [])
        self.assertEqual(data["dependencies"], [])

    def test_json_is_serializable(self):
        data = graph_to_dict(report_for(CLEAN))
        self.assertEqual(json.loads(json.dumps(data)), data)


class CheckRenderTests(unittest.TestCase):
    def test_clean_text(self):
        self.assertEqual(
            render_check(report_for(CLEAN)), "no findings (2 stages, 7 instructions)\n"
        )

    def test_findings_text_and_summary(self):
        text = render_check(report_for(ISSUES, "ctx"))
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Dockerfile:1: warning secret-in-arg: "))
        self.assertEqual(lines[-1], "7 findings: 0 errors, 7 warnings")
        self.assertEqual(len(lines), 8)
        self.assertIn("Dockerfile:2: warning latest-tag: ", text)
        self.assertIn("Dockerfile:2: warning unused-stage: ", text)
        self.assertIn("Dockerfile:4: warning latest-tag: ", text)
        self.assertIn("Dockerfile:4: warning missing-user: ", text)
        self.assertIn("Dockerfile:5: warning secret-in-env: ", text)
        self.assertIn("Dockerfile:6: warning cache-busting-order: ", text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("not-a-real-token", text)

    def test_errors_text(self):
        text = render_check(report_for("FROM alpine\nFROB x\n"))
        self.assertIn("Dockerfile:1: warning latest-tag: ", text)
        self.assertIn(
            "Dockerfile:1: warning missing-user: final stage 0 has no USER instruction and runs as root",
            text,
        )
        self.assertEqual(
            text.splitlines()[-2],
            "Dockerfile:2: error parse-error: unknown instruction 'FROB'",
        )
        self.assertIn("3 findings: 1 error, 2 warnings", text)

    def test_singular_finding_and_error(self):
        text = render_check(report_for("FROM alpine\nUSER 10001\n"))
        self.assertEqual(
            text,
            "Dockerfile:1: warning latest-tag: FROM alpine has no tag; pin a version or digest\n"
            "1 finding: 0 errors, 1 warning\n",
        )
        text = render_check(report_for("FROM alpine\nUSER 10001\nFROM alpine:3.19\nUSER 10001\n"))
        self.assertIn("2 findings: 0 errors, 2 warnings", text)

    def test_trailing_newline(self):
        self.assertTrue(render_check(report_for(ISSUES, "ctx")).endswith("\n"))
        self.assertFalse(render_check(report_for(ISSUES, "ctx")).endswith("\n\n"))

    def test_json_clean(self):
        data = check_to_dict(report_for(CLEAN))
        self.assertEqual(
            list(data),
            [
                "tool",
                "version",
                "command",
                "dockerfile",
                "context",
                "findings",
                "summary",
            ],
        )
        self.assertEqual(data["command"], "check")
        self.assertEqual(data["dockerfile"], "Dockerfile")
        self.assertIsNone(data["context"])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["summary"], {"errors": 0, "warnings": 0, "total": 0})

    def test_json_findings_shape(self):
        data = check_to_dict(report_for(ISSUES, "ctx"))
        self.assertEqual(data["summary"], {"errors": 0, "warnings": 7, "total": 7})
        self.assertEqual(
            list(data["findings"][0]),
            ["line", "severity", "code", "message"],
        )
        self.assertEqual(
            [(finding["line"], finding["code"]) for finding in data["findings"]],
            [
                (1, "secret-in-arg"),
                (2, "latest-tag"),
                (2, "unused-stage"),
                (4, "latest-tag"),
                (4, "missing-user"),
                (5, "secret-in-env"),
                (6, "cache-busting-order"),
            ],
        )
        rendered = json.dumps(data)
        self.assertNotIn("hunter2", rendered)
        self.assertNotIn("not-a-real-token", rendered)

    def test_json_context_present_when_scanned(self):
        context = str(ROOT / "examples" / "clean")
        data = check_to_dict(report_for(CLEAN, context))
        self.assertIsNotNone(data["context"])
        self.assertEqual(data["context"]["path"], context)
        self.assertEqual(data["context"]["files"], 3)
        self.assertEqual(data["context"]["junk_files"], 0)
        self.assertEqual(data["findings"], [])

    def test_json_is_serializable(self):
        data = check_to_dict(report_for("FROM alpine\nFROB\n"))
        self.assertEqual(json.loads(json.dumps(data)), data)


class StatsRenderTests(unittest.TestCase):
    def test_text_without_context(self):
        text = render_stats(report_for(CLEAN))
        self.assertEqual(
            text,
            "Dockerfile stats: Dockerfile\n"
            "Lines: 7\n"
            "Stages: 2\n"
            "Instructions: 7\n"
            "Global args: 0\n"
            "Dependencies: 1\n"
            "Findings: 0 (0 errors, 0 warnings)\n"
            "Context: unavailable (no-such-context-directory)\n",
        )

    def test_text_with_context(self):
        report = report_for(CLEAN, "ctx")
        report.context = ContextReport(
            path="ctx",
            files=6,
            file_bytes=465,
            ignored_files=2,
            ignored_bytes=20,
            referenced_files=3,
            referenced_bytes=400,
            unreferenced_files=1,
            unreferenced_bytes=45,
            junk_files=2,
            junk_bytes=83,
            junk=("a.pyc", "b.pyc"),
            has_dockerignore=True,
        )
        text = render_stats(report)
        self.assertIn(
            "Context: ctx: 6 files (465 bytes, ignored 2, unreferenced 1, junk 2)\n",
            text,
        )
        self.assertIn("Findings: 0 (0 errors, 0 warnings)\n", text)

    def test_text_global_args_and_singular_context(self):
        report = report_for(
            "ARG BASE=alpine:3.19\nFROM $BASE\nFROM alpine:3.19\nUSER 10001\n", "ctx"
        )
        report.context = ContextReport(
            path="ctx",
            files=1,
            file_bytes=1,
            ignored_files=0,
            ignored_bytes=0,
            referenced_files=0,
            referenced_bytes=0,
            unreferenced_files=1,
            unreferenced_bytes=1,
            junk_files=0,
            junk_bytes=0,
            junk=(),
            has_dockerignore=False,
        )
        text = render_stats(report)
        self.assertIn("Instructions: 4\n", text)
        self.assertIn("Global args: 1\n", text)
        self.assertIn("Context: ctx: 1 file (1 byte, ignored 0, unreferenced 1, junk 0)\n", text)

    def test_json_shape(self):
        data = stats_to_dict(report_for(CLEAN))
        self.assertEqual(
            list(data),
            [
                "tool",
                "version",
                "command",
                "dockerfile",
                "lines",
                "stages",
                "instructions",
                "global_args",
                "dependencies",
                "context",
                "findings",
            ],
        )
        self.assertEqual(data["command"], "stats")
        self.assertEqual(data["lines"], 7)
        self.assertEqual(data["stages"], 2)
        self.assertEqual(data["instructions"], 7)
        self.assertEqual(data["global_args"], 0)
        self.assertEqual(data["dependencies"], 1)
        self.assertIsNone(data["context"])
        self.assertEqual(data["findings"], {"errors": 0, "warnings": 0, "total": 0})

    def test_json_counts_match_text(self):
        context = str(ROOT / "examples" / "clean")
        data = stats_to_dict(report_for(CLEAN, context))
        self.assertEqual(data["stages"], 2)
        self.assertEqual(data["findings"], {"errors": 0, "warnings": 0, "total": 0})
        self.assertEqual(data["context"]["path"], context)
        self.assertEqual(data["context"]["files"], 3)

    def test_json_is_serializable(self):
        data = stats_to_dict(report_for(ISSUES))
        self.assertEqual(json.loads(json.dumps(data)), data)


if __name__ == "__main__":
    unittest.main()
