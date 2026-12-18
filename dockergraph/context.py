"""Build-context scanning, ``.dockerignore`` matching and bloat estimates.

This module never reads file contents: it walks the context directory, stats
regular files, applies ``.dockerignore`` rules and compares the result with
the local sources referenced by ``COPY`` and ``ADD`` instructions.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Pattern, Sequence, Tuple

from dockergraph.model import (
    JUNK_NAMES,
    JUNK_SUFFIXES,
    ContextReport,
    Dockerfile,
)

REMOTE_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|git@)")


def _class_regex(pattern: str) -> str:
    """Convert a single glob pattern (``*``, ``?``, ``[...]``, ``**``) to a regex."""
    parts: List[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern.startswith("**/", index):
                parts.append("(?:.*/)?")
                index += 3
            elif pattern.startswith("**", index):
                parts.append(".*")
                index += 2
            else:
                parts.append("[^/]*")
                index += 1
        elif char == "?":
            parts.append("[^/]")
            index += 1
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                parts.append(re.escape("["))
                index += 1
            else:
                body = pattern[index + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                parts.append("[" + body + "]")
                index = end + 1
        else:
            parts.append(re.escape(char))
            index += 1
    return "".join(parts)


def compile_glob(pattern: str) -> Optional[Pattern[str]]:
    try:
        return re.compile("^" + _class_regex(pattern) + "$")
    except re.error:
        return None


def _expand_braces(pattern: str) -> List[str]:
    """Expand the simple ``{a,b}`` alternatives Docker allows in ignore rules."""
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    results: List[str] = []
    for option in match.group(1).split(","):
        expanded = pattern[: match.start()] + option + pattern[match.end() :]
        results.extend(_expand_braces(expanded))
    return results


@dataclass(frozen=True)
class IgnoreRule:
    regex: Pattern[str]
    negated: bool
    dir_only: bool
    has_slash: bool

    def matches(self, candidate: str) -> bool:
        if self.has_slash:
            return self.regex.fullmatch(candidate) is not None
        return any(self.regex.fullmatch(part) is not None for part in candidate.split("/"))


def parse_dockerignore(text: str) -> List[IgnoreRule]:
    rules: List[IgnoreRule] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:].strip()
        if not line:
            continue
        dir_only = line.endswith("/")
        anchored = line.startswith("/")
        line = line.strip("/")
        if not line:
            continue
        line = posixpath.normpath(line)
        has_slash = "/" in line or anchored
        for pattern in _expand_braces(line):
            regex = compile_glob(pattern)
            if regex is None:
                regex = re.compile("^" + re.escape(pattern) + "$")
            rules.append(
                IgnoreRule(regex=regex, negated=negated, dir_only=dir_only, has_slash=has_slash)
            )
    return rules


def is_ignored(relative: str, rules: Sequence[IgnoreRule]) -> bool:
    """Apply rules in order; the last matching rule wins."""
    parts = relative.split("/")
    ignored = False
    for index in range(len(parts)):
        candidate = "/".join(parts[: index + 1])
        is_directory = index < len(parts) - 1
        for rule in rules:
            if rule.dir_only and not is_directory:
                continue
            if rule.matches(candidate):
                ignored = not rule.negated
    return ignored


def load_ignore_rules(context: Path) -> List[IgnoreRule]:
    ignore = context / ".dockerignore"
    if not ignore.is_file():
        return []
    try:
        text = ignore.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return parse_dockerignore(text)


def normalize_source(source: str) -> Optional[str]:
    """Turn a COPY/ADD source into a context-relative prefix or glob.

    Returns ``""`` for the whole context, ``None`` for URLs, VCS references
    and paths that escape the context.
    """
    if REMOTE_RE.match(source):
        return None
    cleaned = posixpath.normpath(source.lstrip("/") or ".")
    if cleaned == ".":
        return ""
    if cleaned == ".." or cleaned.startswith("../"):
        return None
    return cleaned


def _source_matches(relative: str, source: str) -> bool:
    if source == "":
        return True
    if any(char in source for char in "*?["):
        regex = compile_glob(source)
        if regex is not None:
            return regex.fullmatch(relative) is not None
    return relative == source or relative.startswith(source + "/")


def referenced_sources(dockerfile: Dockerfile) -> List[str]:
    sources: List[str] = []
    for stage in dockerfile.stages:
        for instruction in stage.instructions:
            if instruction.keyword not in ("COPY", "ADD") or instruction.external:
                continue
            for source in instruction.sources:
                normalized = normalize_source(source)
                if normalized is not None:
                    sources.append(normalized)
    return sources


def is_junk(relative: str) -> bool:
    for part in relative.split("/"):
        if part in JUNK_NAMES or part.endswith(JUNK_SUFFIXES):
            return True
    return False


def build_context_report(context_path: str, dockerfile: Dockerfile) -> Optional[ContextReport]:
    root = Path(context_path)
    if not root.is_dir():
        return None
    try:
        dockerfile_resolved = Path(dockerfile.path).resolve()
    except OSError:
        return None
    rules = load_ignore_rules(root)
    has_dockerignore = (root / ".dockerignore").is_file()
    sources = referenced_sources(dockerfile)

    entries: List[Tuple[str, int]] = []
    ignored_files = 0
    ignored_bytes = 0
    for current, dirnames, filenames in os.walk(str(root), followlinks=False):
        dirnames.sort()
        filenames.sort()
        directory = Path(current)
        relative_directory = directory.relative_to(root).as_posix()
        for name in filenames:
            full = directory / name
            relative = name if relative_directory == "." else relative_directory + "/" + name
            if relative == ".dockerignore":
                continue
            try:
                resolved = full.resolve()
            except OSError:
                continue
            if resolved == dockerfile_resolved:
                continue
            try:
                size = full.lstat().st_size
            except OSError:
                continue
            if is_ignored(relative, rules):
                ignored_files += 1
                ignored_bytes += size
                continue
            entries.append((relative, size))

    referenced_files = 0
    referenced_bytes = 0
    unreferenced_files = 0
    unreferenced_bytes = 0
    junk: List[str] = []
    junk_bytes = 0
    total_bytes = 0
    for relative, size in entries:
        total_bytes += size
        junk_file = is_junk(relative)
        if junk_file:
            junk.append(relative)
            junk_bytes += size
        referenced = any(_source_matches(relative, source) for source in sources)
        if referenced:
            referenced_files += 1
            referenced_bytes += size
        else:
            unreferenced_files += 1
            unreferenced_bytes += size

    return ContextReport(
        path=context_path,
        files=len(entries),
        file_bytes=total_bytes,
        ignored_files=ignored_files,
        ignored_bytes=ignored_bytes,
        referenced_files=referenced_files,
        referenced_bytes=referenced_bytes,
        unreferenced_files=unreferenced_files,
        unreferenced_bytes=unreferenced_bytes,
        junk_files=len(junk),
        junk_bytes=junk_bytes,
        junk=tuple(junk),
        has_dockerignore=has_dockerignore,
    )
