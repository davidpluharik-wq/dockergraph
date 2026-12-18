"""Build-context scanning and .dockerignore matching tests."""

from __future__ import annotations

import os
import unittest

from dockergraph.context import (
    build_context_report,
    compile_glob,
    is_ignored,
    is_junk,
    load_ignore_rules,
    normalize_source,
    parse_dockerignore,
    referenced_sources,
)
from dockergraph.model import BLOAT_BYTES
from dockergraph.parser import parse_dockerfile, parse_dockerfile_text
from tests.support import TempDirTestCase


class GlobTests(unittest.TestCase):
    def test_star_does_not_cross_slash(self):
        regex = compile_glob("*.pyc")
        self.assertIsNotNone(regex.fullmatch("a.pyc"))
        self.assertIsNone(regex.fullmatch("dir/a.pyc"))

    def test_double_star_prefix_matches_zero_or_more_dirs(self):
        regex = compile_glob("**/x.txt")
        for path in ("x.txt", "a/x.txt", "a/b/x.txt"):
            self.assertIsNotNone(regex.fullmatch(path), path)

    def test_double_star_middle(self):
        regex = compile_glob("src/**/*.py")
        self.assertIsNotNone(regex.fullmatch("src/a.py"))
        self.assertIsNotNone(regex.fullmatch("src/a/b/c.py"))
        self.assertIsNone(regex.fullmatch("other/a.py"))
        self.assertIsNone(regex.fullmatch("src/a.txt"))

    def test_double_star_suffix(self):
        regex = compile_glob("logs/**")
        self.assertIsNotNone(regex.fullmatch("logs/a"))
        self.assertIsNotNone(regex.fullmatch("logs/a/b"))
        self.assertIsNone(regex.fullmatch("logs"))

    def test_question_mark_matches_one_non_slash_character(self):
        regex = compile_glob("a?.txt")
        self.assertIsNotNone(regex.fullmatch("ab.txt"))
        self.assertIsNone(regex.fullmatch("abc.txt"))
        self.assertIsNone(regex.fullmatch("a/.txt"))

    def test_character_class(self):
        regex = compile_glob("file[0-9].txt")
        self.assertIsNotNone(regex.fullmatch("file3.txt"))
        self.assertIsNone(regex.fullmatch("filex.txt"))

    def test_negated_character_class(self):
        regex = compile_glob("[!a].txt")
        self.assertIsNotNone(regex.fullmatch("b.txt"))
        self.assertIsNone(regex.fullmatch("a.txt"))

    def test_literal_special_characters_are_escaped(self):
        regex = compile_glob("a+b.txt")
        self.assertIsNotNone(regex.fullmatch("a+b.txt"))
        self.assertIsNone(regex.fullmatch("aab.txt"))

    def test_unclosed_bracket_is_literal(self):
        regex = compile_glob("[abc")
        self.assertIsNotNone(regex.fullmatch("[abc"))

    def test_invalid_character_range_returns_none(self):
        self.assertIsNone(compile_glob("[z-a]"))


class DockerignoreRuleTests(unittest.TestCase):
    def ignored(self, text, relative):
        return is_ignored(relative, parse_dockerignore(text))

    def test_blank_and_comment_lines_are_skipped(self):
        self.assertEqual(parse_dockerignore("\n# comment\n   \n"), [])

    def test_bang_only_and_slash_only_lines_are_skipped(self):
        self.assertEqual(parse_dockerignore("!\n/\n"), [])

    def test_anchored_root_pattern(self):
        self.assertTrue(self.ignored("/top.txt", "top.txt"))
        self.assertFalse(self.ignored("/top.txt", "sub/top.txt"))

    def test_pattern_with_slash_is_root_relative(self):
        self.assertTrue(self.ignored("docs/*.md", "docs/a.md"))
        self.assertFalse(self.ignored("docs/*.md", "x/docs/a.md"))
        self.assertFalse(self.ignored("docs/*.md", "docs/sub/a.md"))

    def test_component_pattern_matches_anywhere(self):
        self.assertTrue(self.ignored("node_modules", "node_modules/a.js"))
        self.assertTrue(self.ignored("node_modules", "web/node_modules/b.js"))
        self.assertTrue(self.ignored("*.pyc", "a.pyc"))
        self.assertTrue(self.ignored("*.pyc", "pkg/a.pyc"))
        self.assertFalse(self.ignored("*.pyc", "a.pyc.txt"))

    def test_directory_only_rule(self):
        self.assertTrue(self.ignored("build/", "build/out.bin"))
        self.assertTrue(self.ignored("build/", "x/build/out.bin"))
        self.assertFalse(self.ignored("build/", "build"))
        self.assertFalse(self.ignored("build/", "src/rebuild"))

    def test_negation_reincludes(self):
        text = "*.log\n!keep.log\n"
        self.assertTrue(self.ignored(text, "a.log"))
        self.assertFalse(self.ignored(text, "keep.log"))
        self.assertFalse(self.ignored(text, "sub/keep.log"))

    def test_last_matching_rule_wins(self):
        self.assertTrue(self.ignored("!keep.log\n*.log\n", "keep.log"))
        self.assertTrue(self.ignored("*.log\n!keep.log\n*.log\n", "keep.log"))

    def test_negation_inside_excluded_directory(self):
        text = "secrets\n!secrets/public.txt\n"
        self.assertTrue(self.ignored(text, "secrets/private.txt"))
        self.assertFalse(self.ignored(text, "secrets/public.txt"))

    def test_braces_expansion(self):
        text = "*.{log,tmp}\n"
        self.assertTrue(self.ignored(text, "a.log"))
        self.assertTrue(self.ignored(text, "a.tmp"))
        self.assertFalse(self.ignored(text, "a.txt"))

    def test_braces_expansion_with_two_groups(self):
        text = "{a,b}/{c,d}.txt\n"
        self.assertTrue(self.ignored(text, "a/c.txt"))
        self.assertTrue(self.ignored(text, "b/d.txt"))
        self.assertFalse(self.ignored(text, "a/e.txt"))

    def test_patterns_are_normalized(self):
        self.assertTrue(self.ignored("docs/./notes/*.md", "docs/notes/a.md"))

    def test_crlf_lines_are_accepted(self):
        self.assertTrue(self.ignored("*.log\r\n", "a.log"))

    def test_double_slash_is_normalized(self):
        self.assertTrue(self.ignored("a//b.txt", "a/b.txt"))

    def test_anchor_prevents_matching_nested_file(self):
        self.assertTrue(self.ignored("/Makefile", "Makefile"))
        self.assertFalse(self.ignored("/Makefile", "sub/Makefile"))


class LoadIgnoreRulesTests(TempDirTestCase):
    def test_missing_dockerignore_returns_no_rules(self):
        self.assertEqual(load_ignore_rules(self.tmp), [])

    def test_dockerignore_rules_are_loaded(self):
        self.write(".dockerignore", "*.log\n!keep.log\n")
        rules = load_ignore_rules(self.tmp)
        self.assertEqual(len(rules), 2)
        self.assertFalse(rules[0].negated)
        self.assertTrue(rules[1].negated)

    def test_invalid_utf8_is_ignored(self):
        self.write(".dockerignore", b"\xff\xfe*.log\n")
        self.assertEqual(load_ignore_rules(self.tmp), [])

    def test_directory_named_dockerignore_is_ignored(self):
        (self.tmp / ".dockerignore").mkdir()
        self.assertEqual(load_ignore_rules(self.tmp), [])


class NormalizeSourceTests(unittest.TestCase):
    def test_normalize_source_table(self):
        cases = {
            ".": "",
            "./": "",
            "/": "",
            "././": "",
            "app.py": "app.py",
            "./src/": "src",
            "src/../app.py": "app.py",
            "src//app.py": "src/app.py",
            "/abs/path": "abs/path",
            "../secret": None,
            "..": None,
            "src/../../secret": None,
            "https://example.com/app.tgz": None,
            "http://example.com/x": None,
            "git@github.com:org/repo.git": None,
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(normalize_source(source), expected)

    def test_referenced_sources_collects_local_context_copies(self):
        text = (
            "FROM alpine\n"
            "COPY app.py src/ ./\n"
            "ADD https://example.com/x.tgz /tmp/\n"
            "COPY --from=builder /app /app\n"
            "COPY . /app/\n"
            "FROM alpine\n"
            "COPY requirements.txt .\n"
        )
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(referenced_sources(dockerfile), ["app.py", "src", "", "requirements.txt"])

    def test_referenced_sources_skips_parent_escape(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY ../outside /x\n", "Dockerfile")
        self.assertEqual(referenced_sources(dockerfile), [])


class JunkTests(unittest.TestCase):
    def test_junk_names_and_suffixes(self):
        junk = [
            "node_modules/x.js",
            "web/node_modules/pkg/index.js",
            "__pycache__/app.pyc",
            "pkg/a.pyc",
            "pkg/a.pyo",
            "pkg/a.swp",
            "pkg/a.swo",
            "notes.txt~",
            ".git/HEAD",
            ".hg/store",
            ".svn/entries",
            ".venv/bin/python",
            "venv/lib/x.py",
            ".cache/x",
            ".pytest_cache/v",
            ".mypy_cache/v",
            ".ruff_cache/v",
            ".tox/py39",
            ".DS_Store",
            "pkg/.DS_Store",
            "Thumbs.db",
        ]
        for path in junk:
            with self.subTest(path=path):
                self.assertTrue(is_junk(path))

    def test_regular_files_are_not_junk(self):
        for path in (
            "app.py",
            "src/main.py",
            "build/app",
            "distribution/x",
            "notes.txt",
            "my~file",
            ".env",
            "Dockerfile",
            "left-pad.js",
        ):
            with self.subTest(path=path):
                self.assertFalse(is_junk(path))


class ContextReportTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.ctx = self.tmp / "ctx"
        self.ctx.mkdir()

    def dockerfile(self, text):
        return parse_dockerfile_text(text, str(self.ctx / "Dockerfile"))

    def report(self, text):
        return build_context_report(str(self.ctx), self.dockerfile(text))

    def test_missing_context_returns_none(self):
        dockerfile = parse_dockerfile_text("FROM alpine\n", str(self.tmp / "Dockerfile"))
        self.assertIsNone(build_context_report(str(self.tmp / "missing"), dockerfile))

    def test_context_that_is_a_file_returns_none(self):
        path = self.write("file.txt", "x")
        dockerfile = parse_dockerfile_text("FROM alpine\n", str(self.tmp / "Dockerfile"))
        self.assertIsNone(build_context_report(path, dockerfile))

    def test_only_dockerfile_is_metadata(self):
        self.write("ctx/Dockerfile", "FROM alpine\nCOPY . .\n")
        dockerfile = parse_dockerfile(str(self.ctx / "Dockerfile"))
        report = build_context_report(str(self.ctx), dockerfile)
        self.assertEqual(report.files, 0)
        self.assertEqual(report.file_bytes, 0)
        self.assertFalse(report.has_dockerignore)
        self.assertFalse(report.bloat())

    def test_dockerignore_is_metadata_and_sets_flag(self):
        self.write("ctx/Dockerfile", "FROM alpine\nCOPY . .\n")
        self.write("ctx/.dockerignore", "*.log\n")
        dockerfile = parse_dockerfile(str(self.ctx / "Dockerfile"))
        report = build_context_report(str(self.ctx), dockerfile)
        self.assertTrue(report.has_dockerignore)
        self.assertEqual(report.files, 0)
        self.assertEqual(report.ignored_files, 0)

    def test_referenced_files_and_bytes(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/requirements.txt", "de")
        report = self.report("FROM alpine\nCOPY app.py requirements.txt ./\n")
        self.assertEqual(report.path, str(self.ctx))
        self.assertEqual(report.files, 2)
        self.assertEqual(report.file_bytes, 5)
        self.assertEqual(report.referenced_files, 2)
        self.assertEqual(report.referenced_bytes, 5)
        self.assertEqual(report.unreferenced_files, 0)
        self.assertEqual(report.unreferenced_bytes, 0)
        self.assertEqual(report.junk_files, 0)
        self.assertEqual(report.junk, ())
        self.assertFalse(report.has_dockerignore)

    def test_directory_source_matches_subtree(self):
        self.write("ctx/src/a.txt", "a")
        self.write("ctx/src/sub/b.txt", "bb")
        self.write("ctx/other.txt", "ccc")
        report = self.report("FROM alpine\nCOPY src/ /src\n")
        self.assertEqual(report.referenced_files, 2)
        self.assertEqual(report.referenced_bytes, 3)
        self.assertEqual(report.unreferenced_files, 1)
        self.assertEqual(report.unreferenced_bytes, 3)

    def test_whole_context_source_references_everything(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/node_modules/x.js", "dd")
        report = self.report("FROM alpine\nCOPY . /app\n")
        self.assertEqual(report.referenced_files, 2)
        self.assertEqual(report.unreferenced_files, 0)
        self.assertEqual(report.junk_files, 1)
        self.assertEqual(report.junk, ("node_modules/x.js",))

    def test_glob_source_matches_per_path_segment(self):
        self.write("ctx/src/a.py", "1")
        self.write("ctx/src/b.txt", "22")
        self.write("ctx/src/sub/c.py", "333")
        report = self.report("FROM alpine\nCOPY src/*.py .\n")
        self.assertEqual(report.referenced_files, 1)
        self.assertEqual(report.referenced_bytes, 1)
        self.assertEqual(report.unreferenced_files, 2)
        self.assertEqual(report.unreferenced_bytes, 5)

    def test_external_and_url_sources_do_not_reference_context(self):
        self.write("ctx/app.py", "abc")
        text = (
            "FROM alpine AS build\nRUN true\n"
            "FROM alpine\nCOPY --from=build /x /x\nADD https://example.com/x.tgz /tmp/\n"
        )
        report = self.report(text)
        self.assertEqual(report.referenced_files, 0)
        self.assertEqual(report.unreferenced_files, 1)

    def test_ignored_files_are_counted_separately(self):
        self.write("ctx/.dockerignore", "*.log\nnode_modules/\n")
        self.write("ctx/app.py", "abc")
        self.write("ctx/a.log", "1234")
        self.write("ctx/node_modules/x.js", "123456")
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.files, 1)
        self.assertEqual(report.file_bytes, 3)
        self.assertEqual(report.referenced_files, 1)
        self.assertEqual(report.ignored_files, 2)
        self.assertEqual(report.ignored_bytes, 10)
        self.assertEqual(report.unreferenced_files, 0)
        self.assertEqual(report.junk_files, 0)
        self.assertTrue(report.has_dockerignore)
        self.assertFalse(report.bloat())

    def test_junk_detection_and_listing(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/notes.txt~", "1")
        self.write("ctx/.git/HEAD", "22")
        self.write("ctx/__pycache__/app.pyc", "333")
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.junk_files, 3)
        self.assertEqual(report.junk_bytes, 6)
        self.assertEqual(set(report.junk), {"notes.txt~", ".git/HEAD", "__pycache__/app.pyc"})
        self.assertEqual(report.unreferenced_files, 3)
        self.assertEqual(report.unreferenced_bytes, 6)
        self.assertTrue(report.bloat())

    def test_unreferenced_includes_referenced_junk_split(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/extra.bin", "0123456789")
        self.write("ctx/node_modules/x.js", "1234")
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.unreferenced_files, 2)
        self.assertEqual(report.unreferenced_bytes, 14)
        self.assertEqual(report.junk_files, 1)
        self.assertEqual(report.junk_bytes, 4)
        self.assertEqual(report.referenced_files, 1)

    def test_dockerignore_negation_end_to_end(self):
        self.write("ctx/.dockerignore", "*.log\n!keep.log\n")
        self.write("ctx/a.log", "drop")
        self.write("ctx/keep.log", "keep")
        report = self.report("FROM alpine\nCOPY . .\n")
        self.assertEqual(report.ignored_files, 1)
        self.assertEqual(report.ignored_bytes, 4)
        self.assertEqual(report.referenced_files, 1)
        self.assertEqual(report.referenced_bytes, 4)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks are not supported here")
    def test_symlinked_directory_is_not_followed(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        try:
            os.symlink(str(outside), str(self.ctx / "link"))
        except OSError as exc:
            self.skipTest("cannot create symlink: {}".format(exc))
        self.write("ctx/app.py", "abc")
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.files, 1)
        self.assertEqual(report.file_bytes, 3)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks are not supported here")
    def test_symlinked_file_is_counted_as_one_entry(self):
        self.write("ctx/app.py", "abc")
        try:
            os.symlink("app.py", str(self.ctx / "alias.py"))
        except OSError as exc:
            self.skipTest("cannot create symlink: {}".format(exc))
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.files, 2)
        self.assertEqual(report.referenced_files, 1)
        self.assertEqual(report.unreferenced_files, 1)

    def test_dockerfile_outside_context_is_not_scanned(self):
        self.write("outside/Dockerfile", "FROM alpine\nCOPY app.py .\n")
        self.write("ctx/app.py", "abc")
        dockerfile = parse_dockerfile(str(self.tmp / "outside" / "Dockerfile"))
        report = build_context_report(str(self.ctx), dockerfile)
        self.assertEqual(report.files, 1)
        self.assertEqual(report.referenced_files, 1)

    def test_empty_context_directory(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY . .\n", str(self.ctx / "Dockerfile"))
        report = build_context_report(str(self.ctx), dockerfile)
        self.assertEqual(report.files, 0)
        self.assertEqual(report.unreferenced_files, 0)
        self.assertFalse(report.has_dockerignore)
        self.assertFalse(report.bloat())

    def test_report_is_deterministic(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/z.txt", "z")
        self.write("ctx/a.txt", "a")
        dockerfile = self.dockerfile("FROM alpine\nCOPY app.py .\n")
        first = build_context_report(str(self.ctx), dockerfile)
        second = build_context_report(str(self.ctx), dockerfile)
        self.assertEqual(first, second)

    def test_file_contents_are_never_read(self):
        self.write("ctx/app.py", "abc")
        self.write("ctx/binary.bin", b"\xff\xfe\x00\x01" * 10)
        report = self.report("FROM alpine\nCOPY app.py .\n")
        self.assertEqual(report.files, 2)
        self.assertEqual(report.unreferenced_files, 1)
        self.assertEqual(report.unreferenced_bytes, 40)

    def test_bloat_threshold_boundaries(self):
        cases = [
            ("below", BLOAT_BYTES - 1, False),
            ("at", BLOAT_BYTES, True),
            ("above", BLOAT_BYTES + 1, True),
        ]
        for label, size, expected in cases:
            with self.subTest(label=label):
                self.write("ctx/app.py", "abc")
                self.write("ctx/extra.bin", "x" * size)
                report = self.report("FROM alpine\nCOPY app.py .\n")
                self.assertEqual(report.unreferenced_bytes, size)
                self.assertEqual(report.bloat(), expected)

    def test_parent_source_is_not_referenced(self):
        self.write("ctx/app.py", "abc")
        report = self.report("FROM alpine\nCOPY ../outside /x\n")
        self.assertEqual(report.referenced_files, 0)
        self.assertEqual(report.unreferenced_files, 1)


if __name__ == "__main__":
    unittest.main()
