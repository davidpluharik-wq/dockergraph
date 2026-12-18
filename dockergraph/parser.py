"""Parser for a documented subset of Dockerfile syntax.

The parser is line oriented: it joins continuation lines, recognizes parser
directives at the top of the file, splits leading ``--flag`` tokens from the
arguments and turns ``FROM`` lines into stages. Structural problems are
recorded as :class:`ParseError` values instead of raising, so ``check`` can
report every problem in one pass.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

from dockergraph.errors import InputError
from dockergraph.model import Assignment, Dockerfile, Instruction, ParseError, Stage

KNOWN_INSTRUCTIONS = {
    "ADD",
    "ARG",
    "CMD",
    "COPY",
    "ENTRYPOINT",
    "ENV",
    "EXPOSE",
    "FROM",
    "HEALTHCHECK",
    "LABEL",
    "MAINTAINER",
    "ONBUILD",
    "RUN",
    "SHELL",
    "STOPSIGNAL",
    "USER",
    "VOLUME",
    "WORKDIR",
}

FLAG_INSTRUCTIONS = {"FROM", "COPY", "ADD", "RUN"}

COPY_VALUE_FLAGS = {"from", "chown", "chmod", "exclude", "keep-git-dir", "checksum"}
COPY_BOOL_FLAGS = {"link", "parents"}
RUN_FLAGS = {"mount", "network", "security", "device"}

STAGE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
VARIABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DIRECTIVE_RE = re.compile(r"^#\s*(escape|syntax|check)\s*=\s*(.*?)\s*$")
HEAD_RE = re.compile(r"^\s*(\S+)(.*)$", re.S)


def _join_lines(raw: List[str], escape: str, first_line: int = 1) -> List[Tuple[int, str]]:
    """Join continuation lines and drop blank and comment lines."""
    logical: List[Tuple[int, str]] = []
    index = 0
    total = len(raw)
    while index < total:
        line = raw[index]
        start = first_line + index
        index += 1
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        buffer = line
        while True:
            right = buffer.rstrip()
            run = 0
            position = len(right)
            while position > 0 and right[position - 1] == escape:
                run += 1
                position -= 1
            if run % 2 == 0:
                break
            buffer = right[:-1]
            while index < total:
                following = raw[index]
                index += 1
                if not following.strip() or following.strip().startswith("#"):
                    continue
                buffer += following
                break
            else:
                break
        logical.append((start, buffer))
    return logical


def split_words(text: str) -> Optional[List[str]]:
    """Split on whitespace while keeping quoted regions together.

    Returns ``None`` when a quote is left open.
    """
    words: List[str] = []
    current: List[str] = []
    quote: Optional[str] = None
    position = 0
    while position < len(text):
        char = text[position]
        if quote is not None:
            current.append(char)
            if char == quote:
                quote = None
            elif char == "\\" and quote == '"' and position + 1 < len(text):
                position += 1
                current.append(text[position])
        elif char in ('"', "'"):
            quote = char
            current.append(char)
        elif char.isspace():
            if current:
                words.append("".join(current))
                current = []
        else:
            current.append(char)
        position += 1
    if quote is not None:
        return None
    if current:
        words.append("".join(current))
    return words


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _extract_flags(
    keyword: str, rest: str, line: int, errors: List[ParseError]
) -> Tuple[List[str], str]:
    if keyword not in FLAG_INSTRUCTIONS:
        return [], rest
    flags: List[str] = []
    remaining = rest
    while True:
        remaining = remaining.lstrip()
        match = re.match(r"(--\S+)(?:\s+|$)", remaining)
        if not match:
            break
        flag = match.group(1)
        remaining = remaining[match.end() :]
        name, has_value, value = flag[2:].partition("=")
        if keyword == "RUN":
            if name not in RUN_FLAGS:
                errors.append(ParseError(line, "unknown flag '--{}' for RUN".format(name)))
                continue
            if name == "mount" and not has_value:
                parts = remaining.split(None, 1)
                if not parts:
                    errors.append(ParseError(line, "flag '--mount' requires a value"))
                    break
                value = parts[0]
                remaining = parts[1] if len(parts) > 1 else ""
                flag = "--mount={}".format(value)
                has_value = True
            if not has_value:
                errors.append(ParseError(line, "flag '--{}' requires a value".format(name)))
                continue
            flags.append(flag)
            continue
        if keyword == "FROM":
            if name != "platform":
                errors.append(ParseError(line, "unknown flag '--{}' for FROM".format(name)))
                continue
            if not has_value or value == "":
                errors.append(ParseError(line, "flag '--platform' requires a value"))
                continue
            flags.append(flag)
            continue
        # COPY and ADD
        if name in COPY_BOOL_FLAGS:
            if has_value:
                errors.append(ParseError(line, "flag '--{}' does not take a value".format(name)))
                continue
            flags.append(flag)
            continue
        if name not in COPY_VALUE_FLAGS:
            errors.append(ParseError(line, "unknown flag '--{}' for {}".format(name, keyword)))
            continue
        if not has_value or value == "":
            errors.append(ParseError(line, "flag '--{}' requires a value".format(name)))
            continue
        flags.append(flag)
    return flags, remaining.lstrip()


def _parse_from(
    keyword: str,
    flags: List[str],
    arguments: str,
    line: int,
    index: int,
    errors: List[ParseError],
) -> Stage:
    platform: Optional[str] = None
    for flag in flags:
        if flag.startswith("--platform="):
            platform = flag.split("=", 1)[1]
    parts = arguments.split()
    base = parts[0]
    name: Optional[str] = None
    if len(parts) >= 2:
        if parts[1].upper() != "AS":
            errors.append(
                ParseError(line, "unexpected token '{}' after image name".format(parts[1]))
            )
        elif len(parts) != 3:
            errors.append(ParseError(line, "expected exactly one stage name after AS"))
        elif not STAGE_NAME_RE.match(parts[2]):
            errors.append(ParseError(line, "invalid stage name '{}'".format(parts[2])))
        else:
            name = parts[2]
    return Stage(index=index, base=base, name=name, line=line, platform=platform)


def _parse_copy(
    keyword: str, flags: List[str], arguments: str, line: int, errors: List[ParseError]
) -> Optional[Instruction]:
    operands: List[str]
    canonical: str
    if arguments.startswith("["):
        try:
            decoded = json.loads(arguments)
        except ValueError:
            decoded = None
        if not isinstance(decoded, list) or not all(isinstance(item, str) for item in decoded):
            errors.append(ParseError(line, "invalid JSON array for {}".format(keyword)))
            return None
        operands = list(decoded)
        canonical = json.dumps(operands)
    else:
        operands = arguments.split()
        canonical = " ".join(operands)
    if len(operands) < 2:
        errors.append(
            ParseError(line, "{} requires at least one source and a destination".format(keyword))
        )
        return None
    external = any(flag.startswith("--from=") for flag in flags)
    return Instruction(
        keyword=keyword,
        arguments=canonical,
        flags=tuple(flags),
        line=line,
        sources=tuple(operands[:-1]),
        destination=operands[-1],
        external=external,
    )


def _parse_arg(arguments: str, line: int, errors: List[ParseError]) -> Optional[Instruction]:
    words = split_words(arguments)
    if words is None:
        errors.append(ParseError(line, "unterminated quote in ARG"))
        return None
    if len(words) != 1:
        errors.append(ParseError(line, "ARG accepts a single NAME or NAME=VALUE"))
        return None
    token = words[0]
    name, has_default, value = token.partition("=")
    if not VARIABLE_NAME_RE.match(name):
        errors.append(ParseError(line, "invalid ARG name '{}'".format(name)))
        return None
    assignment = Assignment(name=name, value=_unquote(value) if has_default else None, line=line)
    return Instruction(
        keyword="ARG",
        arguments=arguments,
        flags=(),
        line=line,
        assignments=(assignment,),
    )


def _parse_env(arguments: str, line: int, errors: List[ParseError]) -> Optional[Instruction]:
    words = split_words(arguments)
    if words is None:
        errors.append(ParseError(line, "unterminated quote in ENV"))
        return None
    if not words:
        errors.append(ParseError(line, "ENV requires at least one NAME=VALUE"))
        return None
    assignments: List[Assignment] = []
    if "=" not in words[0]:
        name = words[0]
        if not VARIABLE_NAME_RE.match(name):
            errors.append(ParseError(line, "invalid ENV name '{}'".format(name)))
            return None
        remainder = arguments.strip()[len(name) :].strip()
        if not remainder:
            errors.append(ParseError(line, "ENV {} requires a value".format(name)))
            return None
        assignments.append(Assignment(name=name, value=_unquote(remainder), line=line))
    else:
        for word in words:
            name, has_value, value = word.partition("=")
            if not has_value:
                errors.append(ParseError(line, "ENV pair '{}' is missing '='".format(word)))
                return None
            if not VARIABLE_NAME_RE.match(name):
                errors.append(ParseError(line, "invalid ENV name '{}'".format(name)))
                return None
            assignments.append(Assignment(name=name, value=_unquote(value), line=line))
    return Instruction(
        keyword="ENV",
        arguments=arguments,
        flags=(),
        line=line,
        assignments=tuple(assignments),
    )


def parse_dockerfile_text(text: str, path: str) -> Dockerfile:
    raw = text.splitlines()
    dockerfile = Dockerfile(path=path, lines=len(raw))
    errors: List[ParseError] = []
    escape = "\\"

    position = 0
    while position < len(raw):
        directive = DIRECTIVE_RE.match(raw[position].strip())
        if not directive:
            break
        key, value = directive.group(1), directive.group(2)
        if key == "escape":
            if value in ("\\", "`"):
                escape = value
            else:
                errors.append(
                    ParseError(position + 1, "invalid escape directive {!r}".format(value))
                )
        position += 1

    current: Optional[Stage] = None
    for line, logical in _join_lines(raw[position:], escape, position + 1):
        match = HEAD_RE.match(logical)
        if not match:
            continue
        keyword = match.group(1).upper()
        rest = match.group(2).strip()
        if keyword not in KNOWN_INSTRUCTIONS:
            errors.append(ParseError(line, "unknown instruction '{}'".format(match.group(1))))
            continue
        flags, arguments = _extract_flags(keyword, rest, line, errors)
        instruction: Optional[Instruction]
        if keyword == "FROM":
            if not arguments:
                errors.append(ParseError(line, "FROM requires an image"))
                continue
            stage = _parse_from(keyword, flags, arguments, line, len(dockerfile.stages), errors)
            dockerfile.stages.append(stage)
            current = stage
            continue
        if not arguments:
            errors.append(ParseError(line, "{} requires an argument".format(keyword)))
            continue
        if keyword in ("COPY", "ADD"):
            instruction = _parse_copy(keyword, flags, arguments, line, errors)
        elif keyword == "ARG":
            instruction = _parse_arg(arguments, line, errors)
        elif keyword == "ENV":
            instruction = _parse_env(arguments, line, errors)
        elif keyword == "USER":
            if len(arguments.split()) != 1:
                errors.append(ParseError(line, "USER accepts a single user[:group]"))
                continue
            instruction = Instruction(
                keyword=keyword,
                arguments=arguments,
                flags=(),
                line=line,
            )
        else:
            instruction = Instruction(
                keyword=keyword,
                arguments=arguments,
                flags=tuple(flags),
                line=line,
            )
        if instruction is None:
            continue
        if keyword == "ARG" and current is None:
            dockerfile.global_args.extend(instruction.assignments)
            continue
        if current is None:
            errors.append(
                ParseError(line, "{} cannot appear before the first FROM".format(keyword))
            )
            continue
        current.instructions.append(instruction)

    if not dockerfile.stages:
        errors.append(ParseError(1, "no FROM instruction"))
    errors.sort(key=lambda error: (error.line, error.message))
    dockerfile.errors = errors
    return dockerfile


def read_dockerfile(path: str) -> str:
    file_path = Path(path)
    if not file_path.exists():
        raise InputError("cannot read {}: no such file".format(path))
    if file_path.is_dir():
        raise InputError("{} is a directory, expected a Dockerfile".format(path))
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise InputError("cannot read {}: {}".format(path, exc.strerror or exc)) from None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("{} is not valid UTF-8".format(path)) from None


def parse_dockerfile(path: str) -> Dockerfile:
    return parse_dockerfile_text(read_dockerfile(path), path)
