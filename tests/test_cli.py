"""CLI tests: subcommands, exit codes, JSON flag placement and error messages."""

from __future__ import annotations

import json
import unittest

from dockergraph import __version__
from tests.support import ROOT, TempDirTestCase, invoke_cli, run_cli

EXAMPLES = ROOT / "examples"
CLEAN = str(EXAMPLES / "clean" / "Dockerfile")
ISSUES = str(EXAMPLES / "issues" / "Dockerfile")
BROKEN = str(EXAMPLES / "broken" / "Dockerfile")


class CliBasicsTests(TempDirTestCase):
    def test_version_in_process(self):
        code, out, err = invoke_cli("--version")
        self.assertEqual(code, 0)
        self.assertEqual(out, "dockergraph 0.1.0\n")
        self.assertEqual(err, "")

    def test_version_subprocess_matches_package_version(self):
        self.assertEqual(__version__, "0.1.0")
        result = run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "dockergraph {}\n".format(__version__))
        self.assertEqual(result.stderr, "")

    def test_no_command_exits_2(self):
        code, out, err = invoke_cli()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("a command is required", err)
        self.assertIn("inventory, check, graph, stats", err)
        self.assertTrue(err.startswith("dockergraph: "))

    def test_no_command_with_json_exits_2(self):
        code, out, err = invoke_cli("--json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("dockergraph: "))

    def test_unknown_command_exits_2(self):
        code, out, err = invoke_cli("explain", CLEAN)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("invalid choice", err)
        self.assertTrue(err.startswith("dockergraph: "))

    def test_help_lists_commands_and_options(self):
        code, out, err = invoke_cli("--help")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        for word in ("inventory", "check", "graph", "stats", "--json", "--version"):
            self.assertIn(word, out)

    def test_subcommand_help(self):
        for command in ("inventory", "check", "graph", "stats"):
            with self.subTest(command=command):
                code, out, err = invoke_cli(command, "--help")
                self.assertEqual(code, 0)
                self.assertEqual(err, "")
                self.assertIn("DOCKERFILE", out)
                self.assertIn("--json", out)
                self.assertIn("--context", out)

    def test_missing_argument_exits_2(self):
        for command in ("inventory", "check", "graph", "stats"):
            with self.subTest(command=command):
                code, out, err = invoke_cli(command)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("DOCKERFILE", err)

    def test_extra_argument_exits_2(self):
        code, out, err = invoke_cli("check", CLEAN, "extra")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("unrecognized arguments", err)

    def test_missing_file_exits_2(self):
        for command in ("inventory", "check", "graph", "stats"):
            with self.subTest(command=command):
                code, out, err = invoke_cli(command, str(self.tmp / "missing"))
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("dockergraph: cannot read "))
                self.assertIn("no such file", err)

    def test_directory_input_exits_2(self):
        code, out, err = invoke_cli("check", str(self.tmp))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("is a directory", err)

    def test_invalid_utf8_exits_2(self):
        path = self.write("bad", b"FROM alpine\n# \xff\xfe\n")
        code, out, err = invoke_cli("check", path)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err, "dockergraph: {} is not valid UTF-8\n".format(path))

    def test_context_flag_requires_value(self):
        code, out, err = invoke_cli("check", CLEAN, "--context")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("dockergraph: "))


class InventoryCommandTests(TempDirTestCase):
    def test_clean_example_exit_0(self):
        result = run_cli("inventory", CLEAN)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertTrue(result.stdout.startswith("Dockerfile: {}\n".format(CLEAN)))
        self.assertIn("Stages: 2\n", result.stdout)

    def test_json_before_and_after_subcommand_match(self):
        for command in ("inventory", "check", "graph", "stats"):
            target = ISSUES if command in ("check", "stats") else CLEAN
            with self.subTest(command=command):
                before = run_cli("--json", command, target)
                after = run_cli(command, "--json", target)
                self.assertEqual(after.returncode, before.returncode)
                self.assertEqual(after.stderr, "")
                self.assertEqual(after.stdout, before.stdout)
                data = json.loads(before.stdout)
                self.assertEqual(data["command"], command)
                self.assertEqual(data["tool"], "dockergraph")

    def test_json_parse_error_is_empty_stdout(self):
        code, out, err = invoke_cli("--json", "inventory", BROKEN)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("dockergraph: "))

    def test_inventory_does_not_scan_context(self):
        path = self.write("Dockerfile", "FROM alpine:3.19\nCOPY . /app\nUSER 10001\n")
        code, out, err = invoke_cli("--json", "inventory", path, "--context", "missing-dir")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertNotIn("context", data)
        self.assertEqual(len(data["stages"]), 1)

    def test_inventory_accepts_graph_errors(self):
        path = self.write(
            "Dockerfile",
            "FROM alpine:3.19 AS build\nFROM alpine:3.19 AS build\nFROM build AS final\nUSER 10001\n",
        )
        code, out, err = invoke_cli("inventory", path)
        self.assertEqual(code, 0, err)
        self.assertIn("Stages: 3\n", out)


class CheckCommandTests(TempDirTestCase):
    def test_clean_exit_0(self):
        result = run_cli("check", CLEAN)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, "no findings (2 stages, 15 instructions)\n")

    def test_issues_exit_1(self):
        result = run_cli("check", ISSUES)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertIn("10 findings: 0 errors, 10 warnings\n", result.stdout)
        self.assertTrue(result.stdout.startswith("{}:3: warning secret-in-arg: ".format(ISSUES)))
        self.assertNotIn("hunter2", result.stdout)
        self.assertNotIn("not-a-real-token", result.stdout)

    def test_issues_json_exit_1(self):
        result = run_cli("--json", "check", ISSUES)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        data = json.loads(result.stdout)
        self.assertEqual(data["summary"], {"errors": 0, "warnings": 10, "total": 10})
        self.assertEqual(data["context"]["path"], str(EXAMPLES / "issues"))

    def test_broken_exit_1_with_errors(self):
        result = run_cli("check", BROKEN)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertIn("7 findings: 6 errors, 1 warning\n", result.stdout)
        self.assertIn("error parse-error: unknown instruction 'FROBNICATE'", result.stdout)

    def test_broken_json_exit_1(self):
        result = run_cli("check", "--json", BROKEN)
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(data["summary"], {"errors": 6, "warnings": 1, "total": 7})
        codes = [finding["code"] for finding in data["findings"]]
        self.assertEqual(codes.count("parse-error"), 2)
        self.assertEqual(codes.count("stage-order"), 3)

    def test_parse_only_errors_exit_1(self):
        path = self.write("Dockerfile", "FROM alpine:3.19\nFROB x\nUSER 10001\n")
        code, out, err = invoke_cli("check", path)
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn("1 finding: 1 error, 0 warnings\n", out)

    def test_default_context_is_dockerfile_directory(self):
        self.write("ctx/Dockerfile", "FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        self.write("ctx/node_modules/x.js", "1")
        self.write("ctx/.dockerignore", "requirements.txt\n")
        code, out, err = invoke_cli("check", str(self.tmp / "ctx" / "Dockerfile"))
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn("context-bloat", out)
        self.assertIn("node_modules/x.js", out)
        self.assertNotIn("missing-dockerignore", out)

    def test_explicit_context_flag(self):
        dockerfile = self.write("Dockerfile", "FROM alpine:3.19\nCOPY app.py .\nUSER 10001\n")
        self.write("other/app.py", "print('ok')\n")
        self.write("other/.dockerignore", "*.log\n")
        code, out, err = invoke_cli("check", dockerfile, "--context", str(self.tmp / "other"))
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "no findings (1 stage, 3 instructions)\n")

    def test_missing_context_skips_context_findings(self):
        dockerfile = self.write("Dockerfile", "FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        code, out, err = invoke_cli("check", dockerfile, "--context", str(self.tmp / "nope"))
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "no findings (1 stage, 3 instructions)\n")

    def test_missing_context_reported_in_json(self):
        dockerfile = self.write("Dockerfile", "FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        code, out, err = invoke_cli(
            "check", "--json", dockerfile, "--context", str(self.tmp / "nope")
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertIsNone(data["context"])
        self.assertEqual(data["findings"], [])

    def test_secret_values_never_in_json(self):
        path = self.write(
            "Dockerfile",
            "ARG API_TOKEN=top-secret-token\nFROM alpine:3.19\nENV DB_PASSWORD=hunter2\nUSER 10001\n",
        )
        result = run_cli("--json", "check", path)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("top-secret-token", result.stdout)
        self.assertNotIn("hunter2", result.stdout)


class GraphCommandTests(TempDirTestCase):
    def test_clean_example(self):
        result = run_cli("graph", CLEAN)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("Reachable stages: 2 of 2\n", result.stdout)
        self.assertIn("- stage 1 -> stage 0 via --from=builder (line 13)\n", result.stdout)

    def test_issues_graph(self):
        result = run_cli("graph", ISSUES)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Unused stages: 0\n", result.stdout)
        self.assertIn("Reachable stages: 2 of 3\n", result.stdout)

    def test_parse_error_exits_2_with_empty_stdout(self):
        code, out, err = invoke_cli("graph", BROKEN)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("dockergraph: {}:9: ".format(BROKEN)))

    def test_graph_allows_graph_errors(self):
        path = self.write(
            "Dockerfile",
            "FROM alpine:3.19 AS build\nFROM alpine:3.19 AS build\nFROM build AS final\nUSER 10001\n",
        )
        code, out, err = invoke_cli("graph", path)
        self.assertEqual(code, 0, err)
        self.assertIn("Final stage: 2 (final, line 3)\n", out)
        self.assertIn("Unused stages: 1\n", out)
        self.assertIn("- stage 2 -> stage 0 via FROM build (line 3)\n", out)

    def test_json_output(self):
        result = run_cli("graph", "--json", CLEAN)
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        self.assertEqual(data["final"], {"index": 1, "name": "runtime", "line": 10})
        self.assertEqual(data["unused"], [])

    def test_json_parse_error(self):
        result = run_cli("--json", "graph", BROKEN)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("dockergraph: "))


class StatsCommandTests(TempDirTestCase):
    def test_clean_example(self):
        result = run_cli("stats", CLEAN)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("Instructions: 15\n", result.stdout)
        self.assertIn("Dependencies: 2\n", result.stdout)
        self.assertIn("Findings: 0 (0 errors, 0 warnings)\n", result.stdout)
        self.assertIn(
            "Context: {}: 2 files (784 bytes, ignored 0, unreferenced 0, junk 0)\n".format(
                EXAMPLES / "clean"
            ),
            result.stdout,
        )

    def test_issues_example(self):
        result = run_cli("stats", ISSUES)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Stages: 3\n", result.stdout)
        self.assertIn("Instructions: 16\n", result.stdout)
        self.assertIn("Global args: 2\n", result.stdout)
        self.assertIn("Findings: 10 (0 errors, 10 warnings)\n", result.stdout)
        self.assertIn(
            "Context: {}: 6 files (465 bytes, ignored 0, unreferenced 0, junk 2)\n".format(
                EXAMPLES / "issues"
            ),
            result.stdout,
        )

    def test_parse_error_exits_2(self):
        code, out, err = invoke_cli("stats", BROKEN)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("dockergraph: "))

    def test_json_unavailable_context(self):
        dockerfile = self.write("Dockerfile", "FROM alpine:3.19\nUSER 10001\n")
        result = run_cli("stats", "--json", dockerfile, "--context", str(self.tmp / "nope"))
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        self.assertIsNone(data["context"])
        self.assertEqual(data["findings"], {"errors": 0, "warnings": 0, "total": 0})

    def test_text_unavailable_context(self):
        dockerfile = self.write("Dockerfile", "FROM alpine:3.19\nUSER 10001\n")
        missing = str(self.tmp / "nope")
        code, out, err = invoke_cli("stats", dockerfile, "--context", missing)
        self.assertEqual(code, 0, err)
        self.assertIn("Context: unavailable ({})\n".format(missing), out)

    def test_context_flag_before_dockerfile(self):
        code, out, err = invoke_cli("stats", "--context", str(EXAMPLES / "clean"), CLEAN)
        self.assertEqual(code, 0, err)
        self.assertIn("Context: {}: 2 files".format(EXAMPLES / "clean"), out)


class ModuleEntryPointTests(unittest.TestCase):
    def test_python_m_dockergraph(self):
        result = run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "dockergraph 0.1.0\n")

    def test_python_m_dockergraph_without_args(self):
        result = run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("dockergraph: "))


if __name__ == "__main__":
    unittest.main()
