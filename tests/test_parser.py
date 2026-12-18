"""Parser tests for dockergraph."""

from __future__ import annotations

import unittest

from dockergraph.errors import InputError
from dockergraph.model import Assignment, Instruction
from dockergraph.parser import parse_dockerfile, parse_dockerfile_text, split_words
from tests.support import TempDirTestCase


def messages(dockerfile):
    return [error.message for error in dockerfile.errors]


def error_lines(dockerfile):
    return [error.line for error in dockerfile.errors]


def only_instruction(dockerfile, keyword):
    found = [
        instruction
        for stage in dockerfile.stages
        for instruction in stage.instructions
        if instruction.keyword == keyword
    ]
    return found


class FromTests(unittest.TestCase):
    def test_empty_text_reports_no_from(self):
        dockerfile = parse_dockerfile_text("", "Dockerfile")
        self.assertEqual(dockerfile.lines, 0)
        self.assertEqual(dockerfile.stages, [])
        self.assertEqual(dockerfile.errors[0].line, 1)
        self.assertEqual(messages(dockerfile), ["no FROM instruction"])

    def test_comment_and_blank_only_file_reports_no_from(self):
        dockerfile = parse_dockerfile_text("# just a comment\n\n", "Dockerfile")
        self.assertEqual(dockerfile.lines, 2)
        self.assertEqual(dockerfile.stages, [])
        self.assertEqual(messages(dockerfile), ["no FROM instruction"])

    def test_minimal_from(self):
        dockerfile = parse_dockerfile_text("FROM alpine\n", "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(len(dockerfile.stages), 1)
        stage = dockerfile.stages[0]
        self.assertEqual(stage.index, 0)
        self.assertEqual(stage.base, "alpine")
        self.assertIsNone(stage.name)
        self.assertIsNone(stage.platform)
        self.assertEqual(stage.line, 1)
        self.assertEqual(stage.instructions, [])
        self.assertEqual(stage.label(), "stage 0")

    def test_from_with_name_and_platform(self):
        text = "FROM --platform=linux/amd64 python:3.12-slim AS builder\n"
        stage = parse_dockerfile_text(text, "Dockerfile").stages[0]
        self.assertEqual(stage.base, "python:3.12-slim")
        self.assertEqual(stage.name, "builder")
        self.assertEqual(stage.platform, "linux/amd64")
        self.assertEqual(stage.label(), "stage 0 (builder)")

    def test_from_is_case_insensitive_and_names_keep_case(self):
        stage = parse_dockerfile_text("from alpine as BuildStage\n", "Dockerfile").stages[0]
        self.assertEqual(stage.base, "alpine")
        self.assertEqual(stage.name, "BuildStage")

    def test_from_without_image(self):
        dockerfile = parse_dockerfile_text("FROM\n", "Dockerfile")
        self.assertEqual(dockerfile.stages, [])
        self.assertEqual(messages(dockerfile), ["FROM requires an image", "no FROM instruction"])
        self.assertEqual(error_lines(dockerfile), [1, 1])

    def test_from_with_only_platform_flag(self):
        dockerfile = parse_dockerfile_text("FROM --platform=linux/amd64\n", "Dockerfile")
        self.assertEqual(dockerfile.stages, [])
        self.assertEqual(messages(dockerfile), ["FROM requires an image", "no FROM instruction"])

    def test_from_without_image_does_not_consume_stage_index(self):
        dockerfile = parse_dockerfile_text("FROM\nFROM alpine\n", "Dockerfile")
        self.assertEqual(len(dockerfile.stages), 1)
        self.assertEqual(dockerfile.stages[0].index, 0)
        self.assertEqual(dockerfile.stages[0].line, 2)
        self.assertEqual(messages(dockerfile), ["FROM requires an image"])

    def test_from_invalid_stage_name(self):
        dockerfile = parse_dockerfile_text("FROM alpine AS 1bad\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid stage name '1bad'"])
        self.assertEqual(len(dockerfile.stages), 1)
        self.assertIsNone(dockerfile.stages[0].name)
        self.assertEqual(dockerfile.stages[0].base, "alpine")

    def test_from_stage_name_starting_with_dot_rejected(self):
        dockerfile = parse_dockerfile_text("FROM alpine AS .hidden\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid stage name '.hidden'"])

    def test_from_unexpected_token(self):
        dockerfile = parse_dockerfile_text("FROM alpine now\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unexpected token 'now' after image name"])
        self.assertEqual(dockerfile.stages[0].name, None)

    def test_from_as_without_name(self):
        dockerfile = parse_dockerfile_text("FROM alpine AS\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["expected exactly one stage name after AS"])

    def test_from_as_with_two_names(self):
        dockerfile = parse_dockerfile_text("FROM alpine AS a b\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["expected exactly one stage name after AS"])

    def test_from_unknown_flag_is_reported_but_stage_survives(self):
        dockerfile = parse_dockerfile_text("FROM --foo=bar alpine\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown flag '--foo' for FROM"])
        self.assertEqual(len(dockerfile.stages), 1)
        self.assertEqual(dockerfile.stages[0].base, "alpine")

    def test_from_platform_missing_value(self):
        dockerfile = parse_dockerfile_text("FROM --platform alpine\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["flag '--platform' requires a value"])
        self.assertEqual(dockerfile.stages[0].base, "alpine")
        self.assertIsNone(dockerfile.stages[0].platform)

    def test_stage_indices_follow_from_order(self):
        text = "FROM alpine AS one\nFROM alpine AS two\nFROM alpine AS three\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual([stage.index for stage in dockerfile.stages], [0, 1, 2])
        self.assertEqual([stage.name for stage in dockerfile.stages], ["one", "two", "three"])

    def test_from_arguments_are_not_split_further(self):
        text = "FROM registry.example.com:5000/team@sha256:abc\n"
        stage = parse_dockerfile_text(text, "Dockerfile").stages[0]
        self.assertEqual(stage.base, "registry.example.com:5000/team@sha256:abc")


class ContinuationTests(unittest.TestCase):
    def test_backslash_continuation_joins_lines(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nRUN echo one \\\n    two\n", "Dockerfile")
        instructions = only_instruction(dockerfile, "RUN")
        self.assertEqual(len(instructions), 1)
        self.assertEqual(instructions[0].arguments, "echo one     two")
        self.assertEqual(instructions[0].line, 2)

    def test_continuation_skips_comments_and_blank_lines(self):
        text = "FROM alpine\nRUN echo one \\\n# a comment\n\n    two\n"
        instruction = only_instruction(parse_dockerfile_text(text, "Dockerfile"), "RUN")[0]
        self.assertEqual(instruction.arguments, "echo one     two")
        self.assertEqual(instruction.line, 2)

    def test_line_numbers_count_physical_lines(self):
        text = "FROM alpine\nRUN echo a \\\n  b\nRUN echo c\n"
        instructions = only_instruction(parse_dockerfile_text(text, "Dockerfile"), "RUN")
        self.assertEqual(
            [(item.line, item.arguments) for item in instructions],
            [
                (2, "echo a   b"),
                (4, "echo c"),
            ],
        )

    def test_even_number_of_trailing_backslashes_is_not_a_continuation(self):
        text = "FROM alpine\nRUN echo \\\\\nRUN echo two\n"
        instructions = only_instruction(parse_dockerfile_text(text, "Dockerfile"), "RUN")
        self.assertEqual(len(instructions), 2)
        self.assertEqual(instructions[0].arguments, "echo \\\\")
        self.assertEqual(instructions[1].arguments, "echo two")
        self.assertEqual(instructions[1].line, 3)

    def test_backtick_escape_directive(self):
        text = "# escape=`\nFROM alpine\nRUN echo one `\n    two\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        instruction = only_instruction(dockerfile, "RUN")[0]
        self.assertEqual(instruction.arguments, "echo one     two")

    def test_backtick_escape_directive_with_spaces(self):
        text = "# escape = `\nFROM alpine\nRUN echo one `\n    two\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        instruction = only_instruction(dockerfile, "RUN")[0]
        self.assertEqual(instruction.arguments, "echo one     two")

    def test_invalid_escape_directive_is_reported(self):
        dockerfile = parse_dockerfile_text("# escape=x\nFROM alpine\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid escape directive 'x'"])
        self.assertEqual(error_lines(dockerfile), [1])
        self.assertEqual(len(dockerfile.stages), 1)

    def test_continuation_at_end_of_file(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nRUN echo hi \\\n", "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo hi")

    def test_comment_inside_continuation_before_first_instruction(self):
        text = "FROM alpine \\\n# comment\nAS final\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.stages[0].name, "final")
        self.assertEqual(dockerfile.stages[0].line, 1)

    def test_crlf_line_endings_are_accepted(self):
        dockerfile = parse_dockerfile_text(
            "FROM alpine\r\nRUN echo hi \\\r\n  there\r\n", "Dockerfile"
        )
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo hi   there")


class DirectiveTests(unittest.TestCase):
    def test_syntax_and_check_directives_are_ignored(self):
        text = "# syntax=docker/dockerfile:1.7\n# check=skip=all\nFROM alpine\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(dockerfile.lines, 3)
        self.assertEqual(dockerfile.stages[0].line, 3)

    def test_regular_comment_stops_directive_scanning(self):
        text = "# hello\n# escape=`\nFROM alpine\nRUN echo a `\n  b\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown instruction 'b'"])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo a `")

    def test_directive_after_blank_line_is_an_ordinary_comment(self):
        text = "\n# escape=`\nFROM alpine\nRUN echo a `\n  b\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown instruction 'b'"])

    def test_multiple_escape_directives_last_one_wins(self):
        text = "# escape=`\n# escape=\\\nFROM alpine\nRUN echo a \\\n  b\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo a   b")


class CopyAddTests(unittest.TestCase):
    def parse_instruction(self, line):
        dockerfile = parse_dockerfile_text("FROM alpine\n" + line + "\n", "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        return dockerfile.stages[0].instructions[0]

    def test_copy_operands(self):
        instruction = self.parse_instruction("COPY src1 src2 /dest")
        self.assertEqual(instruction.keyword, "COPY")
        self.assertEqual(instruction.sources, ("src1", "src2"))
        self.assertEqual(instruction.destination, "/dest")
        self.assertFalse(instruction.external)
        self.assertEqual(instruction.flags, ())
        self.assertEqual(instruction.arguments, "src1 src2 /dest")

    def test_copy_json_form(self):
        instruction = self.parse_instruction('COPY ["file name.txt", "/app/"]')
        self.assertEqual(instruction.sources, ("file name.txt",))
        self.assertEqual(instruction.destination, "/app/")
        self.assertEqual(instruction.arguments, '["file name.txt", "/app/"]')
        self.assertEqual(instruction.line, 2)

    def test_copy_json_single_operand_is_an_error(self):
        dockerfile = parse_dockerfile_text('FROM alpine\nCOPY ["only"]\n', "Dockerfile")
        self.assertEqual(
            messages(dockerfile), ["COPY requires at least one source and a destination"]
        )
        self.assertEqual(dockerfile.stages[0].instructions, [])

    def test_copy_json_invalid_syntax_is_an_error(self):
        dockerfile = parse_dockerfile_text('FROM alpine\nCOPY ["broken] \n', "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid JSON array for COPY"])

    def test_copy_json_non_string_items_are_an_error(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY [1, 2]\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid JSON array for COPY"])

    def test_copy_json_empty_array_is_an_error(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY []\n", "Dockerfile")
        self.assertEqual(
            messages(dockerfile), ["COPY requires at least one source and a destination"]
        )

    def test_copy_missing_destination(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY onlyone\n", "Dockerfile")
        self.assertEqual(
            messages(dockerfile), ["COPY requires at least one source and a destination"]
        )

    def test_add_missing_destination(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nADD onlyone\n", "Dockerfile")
        self.assertEqual(
            messages(dockerfile), ["ADD requires at least one source and a destination"]
        )

    def test_copy_with_from_flag_is_external(self):
        instruction = self.parse_instruction("COPY --from=builder /app /app")
        self.assertTrue(instruction.external)
        self.assertEqual(instruction.flags, ("--from=builder",))
        self.assertEqual(instruction.sources, ("/app",))
        self.assertEqual(instruction.destination, "/app")

    def test_add_with_from_flag_is_external(self):
        instruction = self.parse_instruction("ADD --from=0 /app /app")
        self.assertTrue(instruction.external)
        self.assertEqual(instruction.keyword, "ADD")

    def test_copy_value_flag_missing_value(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY --chown /a /b\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["flag '--chown' requires a value"])
        instruction = dockerfile.stages[0].instructions[0]
        self.assertEqual(instruction.flags, ())
        self.assertEqual(instruction.sources, ("/a",))
        self.assertEqual(instruction.destination, "/b")

    def test_copy_value_flag_empty_value(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY --chown= /a /b\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["flag '--chown' requires a value"])
        self.assertEqual(dockerfile.stages[0].instructions[0].flags, ())

    def test_copy_unknown_flag(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY --bogus=1 a b\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown flag '--bogus' for COPY"])
        self.assertEqual(dockerfile.stages[0].instructions[0].flags, ())

    def test_copy_boolean_flag_with_value_is_an_error(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY --link=true a b\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["flag '--link' does not take a value"])

    def test_copy_boolean_and_value_flags_accepted(self):
        instruction = self.parse_instruction(
            "COPY --link --parents --chmod=755 --chown=1000:1000 --exclude=*.log a b"
        )
        self.assertEqual(
            instruction.flags,
            ("--link", "--parents", "--chmod=755", "--chown=1000:1000", "--exclude=*.log"),
        )
        self.assertEqual(instruction.sources, ("a",))
        self.assertEqual(instruction.destination, "b")

    def test_copy_with_flags_only_is_missing_arguments(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nCOPY --link\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["COPY requires an argument"])

    def test_instruction_text_includes_flags(self):
        instruction = self.parse_instruction("COPY --from=builder --chown=1000 /app /app")
        self.assertEqual(instruction.text(), "COPY --from=builder --chown=1000 /app /app")

    def test_non_flag_instruction_keeps_double_dash_arguments(self):
        instruction = self.parse_instruction("CMD --help")
        self.assertEqual(instruction.keyword, "CMD")
        self.assertEqual(instruction.flags, ())
        self.assertEqual(instruction.arguments, "--help")


class RunFlagTests(unittest.TestCase):
    def parse_run(self, line):
        dockerfile = parse_dockerfile_text("FROM alpine\n" + line + "\n", "Dockerfile")
        return dockerfile, only_instruction(dockerfile, "RUN")

    def test_run_network_flag(self):
        dockerfile, runs = self.parse_run("RUN --network=none echo hi")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(runs[0].flags, ("--network=none",))
        self.assertEqual(runs[0].arguments, "echo hi")

    def test_run_mount_equals_form(self):
        dockerfile, runs = self.parse_run(
            "RUN --mount=type=bind,from=builder,source=/src pip install ."
        )
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(runs[0].flags, ("--mount=type=bind,from=builder,source=/src",))
        self.assertEqual(runs[0].arguments, "pip install .")

    def test_run_mount_space_form(self):
        dockerfile, runs = self.parse_run(
            "RUN --mount type=cache,target=/root/.cache pip install ."
        )
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(runs[0].flags, ("--mount=type=cache,target=/root/.cache",))
        self.assertEqual(runs[0].arguments, "pip install .")

    def test_run_security_flag(self):
        dockerfile, runs = self.parse_run("RUN --security=insecure echo hi")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(runs[0].flags, ("--security=insecure",))

    def test_run_unknown_flag(self):
        dockerfile, runs = self.parse_run("RUN --bogus=1 echo hi")
        self.assertEqual(messages(dockerfile), ["unknown flag '--bogus' for RUN"])
        self.assertEqual(runs[0].flags, ())
        self.assertEqual(runs[0].arguments, "echo hi")

    def test_run_flag_missing_value(self):
        dockerfile, runs = self.parse_run("RUN --network")
        self.assertEqual(
            messages(dockerfile),
            ["RUN requires an argument", "flag '--network' requires a value"],
        )
        self.assertEqual(runs, [])

    def test_run_mount_missing_value(self):
        dockerfile, runs = self.parse_run("RUN --mount")
        self.assertEqual(
            messages(dockerfile),
            ["RUN requires an argument", "flag '--mount' requires a value"],
        )
        self.assertEqual(runs, [])

    def test_run_without_arguments(self):
        dockerfile, runs = self.parse_run("RUN")
        self.assertEqual(messages(dockerfile), ["RUN requires an argument"])
        self.assertEqual(runs, [])


class ArgParserTests(unittest.TestCase):
    def test_arg_without_default(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG VERSION\n", "Dockerfile")
        instruction = only_instruction(dockerfile, "ARG")[0]
        self.assertEqual(instruction.assignments, (Assignment("VERSION", None, 2),))
        self.assertFalse(instruction.assignments[0].is_literal())
        self.assertEqual(instruction.text(), "ARG VERSION")

    def test_arg_with_default(self):
        dockerfile = parse_dockerfile_text('FROM alpine\nARG VERSION="3.12"\n', "Dockerfile")
        assignment = only_instruction(dockerfile, "ARG")[0].assignments[0]
        self.assertEqual(assignment.value, "3.12")
        self.assertTrue(assignment.is_literal())

    def test_arg_quoted_default_with_spaces(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG GREETING='hello world'\n", "x")
        assignment = only_instruction(dockerfile, "ARG")[0].assignments[0]
        self.assertEqual(assignment.value, "hello world")

    def test_arg_empty_default_is_not_literal(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG EMPTY=\n", "Dockerfile")
        assignment = only_instruction(dockerfile, "ARG")[0].assignments[0]
        self.assertEqual(assignment.value, "")
        self.assertFalse(assignment.is_literal())

    def test_arg_variable_reference_is_not_literal(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG COPY=$SOURCE\n", "Dockerfile")
        assignment = only_instruction(dockerfile, "ARG")[0].assignments[0]
        self.assertEqual(assignment.value, "$SOURCE")
        self.assertFalse(assignment.is_literal())

    def test_arg_invalid_name(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG 1BAD=1\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["invalid ARG name '1BAD'"])
        self.assertEqual(only_instruction(dockerfile, "ARG"), [])

    def test_arg_two_words(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG A B\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["ARG accepts a single NAME or NAME=VALUE"])

    def test_arg_unterminated_quote(self):
        dockerfile = parse_dockerfile_text('FROM alpine\nARG A="x\n', "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unterminated quote in ARG"])

    def test_global_args_are_kept_before_first_from(self):
        text = "ARG BASE=alpine:3.19\nARG USER\nFROM $BASE AS final\nARG STAGE=1\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(
            dockerfile.global_args,
            [Assignment("BASE", "alpine:3.19", 1), Assignment("USER", None, 2)],
        )
        self.assertEqual(
            [a.name for a in only_instruction(dockerfile, "ARG")[0].assignments], ["STAGE"]
        )
        self.assertEqual(dockerfile.instruction_count(), 4)

    def test_arg_requires_argument(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nARG\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["ARG requires an argument"])


class EnvParserTests(unittest.TestCase):
    def parse_env(self, line):
        dockerfile = parse_dockerfile_text("FROM alpine\n" + line + "\n", "Dockerfile")
        instructions = only_instruction(dockerfile, "ENV")
        return dockerfile, instructions

    def test_env_pairs(self):
        dockerfile, instructions = self.parse_env("ENV A=1 B=two")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(
            instructions[0].assignments,
            (Assignment("A", "1", 2), Assignment("B", "two", 2)),
        )

    def test_env_legacy_form(self):
        dockerfile, instructions = self.parse_env("ENV GREETING hello world")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(instructions[0].assignments, (Assignment("GREETING", "hello world", 2),))

    def test_env_quoted_values_keep_spaces(self):
        dockerfile, instructions = self.parse_env("ENV A=\"hello world\" B='x y'")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(
            [assignment.value for assignment in instructions[0].assignments],
            ["hello world", "x y"],
        )

    def test_env_single_quotes_keep_double_quotes(self):
        dockerfile, instructions = self.parse_env("ENV A='say \"hi\"'")
        self.assertEqual(instructions[0].assignments[0].value, 'say "hi"')

    def test_env_empty_value(self):
        dockerfile, instructions = self.parse_env("ENV A=")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(instructions[0].assignments[0].value, "")

    def test_env_pair_without_equals(self):
        dockerfile, instructions = self.parse_env("ENV A=1 B")
        self.assertEqual(messages(dockerfile), ["ENV pair 'B' is missing '='"])
        self.assertEqual(instructions, [])

    def test_env_invalid_pair_name(self):
        dockerfile, instructions = self.parse_env("ENV 1A=x")
        self.assertEqual(messages(dockerfile), ["invalid ENV name '1A'"])
        self.assertEqual(instructions, [])

    def test_env_legacy_invalid_name(self):
        dockerfile, instructions = self.parse_env("ENV 1A hello")
        self.assertEqual(messages(dockerfile), ["invalid ENV name '1A'"])
        self.assertEqual(instructions, [])

    def test_env_legacy_missing_value(self):
        dockerfile, instructions = self.parse_env("ENV NAME")
        self.assertEqual(messages(dockerfile), ["ENV NAME requires a value"])
        self.assertEqual(instructions, [])

    def test_env_unterminated_quote(self):
        dockerfile, instructions = self.parse_env('ENV A="oops')
        self.assertEqual(messages(dockerfile), ["unterminated quote in ENV"])
        self.assertEqual(instructions, [])

    def test_env_requires_argument(self):
        dockerfile, instructions = self.parse_env("ENV")
        self.assertEqual(messages(dockerfile), ["ENV requires an argument"])
        self.assertEqual(instructions, [])


class MiscInstructionTests(unittest.TestCase):
    def test_user_single_argument(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nUSER app:app\n", "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        instruction = only_instruction(dockerfile, "USER")[0]
        self.assertEqual(instruction.arguments, "app:app")

    def test_user_with_extra_words_is_an_error(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nUSER app extra\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["USER accepts a single user[:group]"])
        self.assertEqual(only_instruction(dockerfile, "USER"), [])

    def test_unknown_instruction_keeps_original_case(self):
        dockerfile = parse_dockerfile_text("FROM alpine\nfrobnicate x\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown instruction 'frobnicate'"])
        self.assertEqual(error_lines(dockerfile), [2])

    def test_instruction_before_first_from_is_an_error(self):
        dockerfile = parse_dockerfile_text("ENV A=1\nFROM alpine\n", "Dockerfile")
        self.assertEqual(messages(dockerfile), ["ENV cannot appear before the first FROM"])
        self.assertEqual(error_lines(dockerfile), [1])
        self.assertEqual(len(dockerfile.stages), 1)

    def test_no_from_and_instruction_before_from_are_sorted(self):
        dockerfile = parse_dockerfile_text("ENV A=1\n", "Dockerfile")
        self.assertEqual(
            messages(dockerfile),
            ["ENV cannot appear before the first FROM", "no FROM instruction"],
        )
        self.assertEqual(error_lines(dockerfile), [1, 1])

    def test_instruction_keywords_are_uppercased(self):
        text = "from alpine\nrun echo hi\ncopy app.py /app/\nuser 1000\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        keywords = [item.keyword for item in dockerfile.stages[0].instructions]
        self.assertEqual(keywords, ["RUN", "COPY", "USER"])

    def test_healthcheck_options_stay_in_arguments(self):
        text = "FROM alpine\nHEALTHCHECK --interval=30s --timeout=3s CMD true\n"
        instruction = only_instruction(parse_dockerfile_text(text, "Dockerfile"), "HEALTHCHECK")[0]
        self.assertEqual(instruction.flags, ())
        self.assertEqual(instruction.arguments, "--interval=30s --timeout=3s CMD true")

    def test_json_cmd_and_entrypoint_kept_verbatim(self):
        text = 'FROM alpine\nCMD ["python", "-V"]\nENTRYPOINT ["/bin/tini", "--"]\n'
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(only_instruction(dockerfile, "CMD")[0].arguments, '["python", "-V"]')
        self.assertEqual(
            only_instruction(dockerfile, "ENTRYPOINT")[0].arguments, '["/bin/tini", "--"]'
        )

    def test_whitespace_only_file(self):
        dockerfile = parse_dockerfile_text("   \n\n\t\n", "Dockerfile")
        self.assertEqual(dockerfile.lines, 3)
        self.assertEqual(messages(dockerfile), ["no FROM instruction"])

    def test_leading_whitespace_before_instruction_is_allowed(self):
        dockerfile = parse_dockerfile_text("FROM alpine\n    RUN echo hi\n", "Dockerfile")
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo hi")

    def test_instruction_count_includes_from_and_global_args(self):
        text = "ARG BASE=alpine\nFROM $BASE AS one\nRUN echo a\nFROM one AS two\nUSER 1000\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(dockerfile.instruction_count(), 5)

    def test_unknown_instruction_does_not_stop_parsing(self):
        text = "FROM alpine\nBOGUS x\nRUN echo ok\n"
        dockerfile = parse_dockerfile_text(text, "Dockerfile")
        self.assertEqual(messages(dockerfile), ["unknown instruction 'BOGUS'"])
        self.assertEqual(only_instruction(dockerfile, "RUN")[0].arguments, "echo ok")

    def test_instruction_text_without_arguments_or_flags(self):
        instruction = Instruction(keyword="RUN", arguments="", flags=(), line=1)
        self.assertEqual(instruction.text(), "RUN")


class SplitWordsTests(unittest.TestCase):
    def test_plain_words(self):
        self.assertEqual(split_words("a b\tc"), ["a", "b", "c"])

    def test_quoted_word_with_spaces(self):
        self.assertEqual(split_words('A="x y" B=1'), ['A="x y"', "B=1"])

    def test_single_quoted_word(self):
        self.assertEqual(split_words("A='x y'"), ["A='x y'"])

    def test_empty_string(self):
        self.assertEqual(split_words(""), [])

    def test_whitespace_only(self):
        self.assertEqual(split_words("   "), [])

    def test_unterminated_double_quote(self):
        self.assertIsNone(split_words('A="x'))

    def test_unterminated_single_quote(self):
        self.assertIsNone(split_words("A='x"))


class ReadFileTests(TempDirTestCase):
    def test_parse_dockerfile_reads_a_file(self):
        path = self.write("Dockerfile", "FROM alpine\nRUN echo hi\n")
        dockerfile = parse_dockerfile(path)
        self.assertEqual(dockerfile.path, path)
        self.assertEqual(dockerfile.errors, [])
        self.assertEqual(dockerfile.stages[0].instructions[0].arguments, "echo hi")

    def test_missing_file(self):
        missing = str(self.tmp / "Dockerfile")
        with self.assertRaises(InputError) as caught:
            parse_dockerfile(missing)
        self.assertEqual(str(caught.exception), "cannot read {}: no such file".format(missing))

    def test_directory_instead_of_file(self):
        directory = str(self.tmp / "dir")
        (self.tmp / "dir").mkdir()
        with self.assertRaises(InputError) as caught:
            parse_dockerfile(directory)
        self.assertEqual(
            str(caught.exception),
            "{} is a directory, expected a Dockerfile".format(directory),
        )

    def test_invalid_utf8(self):
        path = self.write("Dockerfile", b"FROM alpine\n# \xff\xfe\n")
        with self.assertRaises(InputError) as caught:
            parse_dockerfile(path)
        self.assertEqual(str(caught.exception), "{} is not valid UTF-8".format(path))

    def test_path_is_stored_verbatim(self):
        dockerfile = parse_dockerfile_text("FROM alpine\n", "some/relative/Dockerfile")
        self.assertEqual(dockerfile.path, "some/relative/Dockerfile")

    def test_utf8_content_is_accepted(self):
        path = self.write("Dockerfile", 'FROM alpine\nLABEL note="příliš žluťoučký kůň"\n')
        dockerfile = parse_dockerfile(path)
        self.assertEqual(dockerfile.errors, [])
        self.assertIn("příliš", dockerfile.stages[0].instructions[0].arguments)


if __name__ == "__main__":
    unittest.main()
