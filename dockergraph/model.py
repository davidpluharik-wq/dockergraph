"""Data model for parsed Dockerfiles, stage graphs, findings and context estimates."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class Assignment:
    """An ARG default or ENV variable written on one instruction."""

    name: str
    value: Optional[str]
    line: int

    def is_literal(self) -> bool:
        return self.value is not None and self.value != "" and "$" not in self.value


@dataclass(frozen=True)
class Instruction:
    keyword: str
    arguments: str
    flags: Tuple[str, ...]
    line: int
    sources: Tuple[str, ...] = ()
    destination: Optional[str] = None
    external: bool = False
    assignments: Tuple[Assignment, ...] = ()

    def text(self) -> str:
        parts = [self.keyword]
        parts.extend(self.flags)
        if self.arguments:
            parts.append(self.arguments)
        return " ".join(parts)


@dataclass
class Stage:
    index: int
    base: str
    name: Optional[str]
    line: int
    platform: Optional[str] = None
    instructions: List[Instruction] = field(default_factory=list)

    def label(self) -> str:
        if self.name is not None:
            return "stage {} ({})".format(self.index, self.name)
        return "stage {}".format(self.index)


@dataclass(frozen=True)
class ParseError:
    line: int
    message: str


@dataclass
class Dockerfile:
    path: str
    lines: int
    global_args: List[Assignment] = field(default_factory=list)
    stages: List[Stage] = field(default_factory=list)
    errors: List[ParseError] = field(default_factory=list)

    def instruction_count(self) -> int:
        """Count Dockerfile instructions: global ARG lines, FROM lines and stage lines."""
        return sum(len(stage.instructions) + 1 for stage in self.stages) + len(self.global_args)


@dataclass(frozen=True)
class Dependency:
    stage: int
    target: int
    kind: str
    reference: str
    line: int


@dataclass
class StageGraph:
    dockerfile: Dockerfile
    dependencies: List[Dependency]
    reachable: List[int]
    final: Optional[int]


@dataclass(frozen=True)
class Finding:
    line: int
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class ContextReport:
    path: str
    files: int
    file_bytes: int
    ignored_files: int
    ignored_bytes: int
    referenced_files: int
    referenced_bytes: int
    unreferenced_files: int
    unreferenced_bytes: int
    junk_files: int
    junk_bytes: int
    junk: Tuple[str, ...] = ()
    has_dockerignore: bool = False

    def bloat(self) -> bool:
        return bool(self.junk_files) or self.unreferenced_bytes >= BLOAT_BYTES


BLOAT_BYTES = 65536

JUNK_NAMES = (
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".venv",
    "venv",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "node_modules",
    ".DS_Store",
    "Thumbs.db",
)

JUNK_SUFFIXES = (".pyc", ".pyo", ".swp", ".swo", "~")
