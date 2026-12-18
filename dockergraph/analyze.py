"""Stage-graph resolution, findings and the combined report for dockergraph."""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from dockergraph.context import REMOTE_RE, build_context_report
from dockergraph.errors import InputError
from dockergraph.model import (
    BLOAT_BYTES,
    ContextReport,
    Dependency,
    Dockerfile,
    Finding,
    Instruction,
    Stage,
    StageGraph,
)
from dockergraph.parser import parse_dockerfile

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"

SECRET_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "credential",
)
SECRET_SEGMENTS = ("pwd", "pass", "passphrase")

INSTALLER_RE = re.compile(
    r"(?:^|&&|;|\|\|)\s*(?:sudo\s+)?(?:"
    r"pip3?(?:\.\d+)? install|python3?(?:\.\d+)? -m pip install|uv (?:pip )?(?:install|sync)|"
    r"npm (?:ci|install)|yarn(?: install| add)?|pnpm install|"
    r"go (?:mod download|build|get|install)|cargo (?:build|fetch|install)|"
    r"bundle install|composer install|pipenv install|poetry install|"
    r"(?:apt-get|apt) install|apk add|dnf install|yum install|"
    r"gem install|dotnet restore|mvn (?:package|install|verify)|"
    r"gradle (?:build|assemble)|mix deps\.get)\b"
)

MANIFEST_PATTERNS = (
    "requirements*.txt",
    "constraints*.txt",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "Pipfile",
    "Pipfile.lock",
    "setup.py",
    "setup.cfg",
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "go.mod",
    "go.sum",
    "Cargo.toml",
    "Cargo.lock",
    "Gemfile",
    "Gemfile.lock",
    "composer.json",
    "composer.lock",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "*.csproj",
    "*.fsproj",
    "*.sln",
    "global.json",
    "Directory.Build.props",
    "packages.lock.json",
    "mix.exs",
    "mix.lock",
    "deno.json",
    "deno.lock",
    "bun.lock",
    "bun.lockb",
)


@dataclass
class Report:
    """Everything the renderers need about one Dockerfile and its context."""

    dockerfile: Dockerfile
    context: Optional[ContextReport]
    context_path: str
    graph: StageGraph
    findings: List[Finding]


def plural(count: int, singular: str, plural_form: Optional[str] = None) -> str:
    if count == 1:
        return "{} {}".format(count, singular)
    if plural_form is None:
        plural_form = singular + "s"
    return "{} {}".format(count, plural_form)


def format_bytes(count: int) -> str:
    return plural(count, "byte")


def load_valid_dockerfile(path: str) -> Dockerfile:
    dockerfile = parse_dockerfile(path)
    if dockerfile.errors:
        first = dockerfile.errors[0]
        raise InputError("{}:{}: {}".format(path, first.line, first.message))
    return dockerfile


def default_context(path: str) -> str:
    parent = os.path.dirname(path.rstrip("/\\"))
    return parent if parent else "."


def is_secret_name(name: str) -> bool:
    lowered = name.lower()
    if any(token in lowered for token in SECRET_SUBSTRINGS):
        return True
    segments = [part for part in re.split(r"[^a-z0-9]+", lowered) if part]
    return any(part in SECRET_SEGMENTS for part in segments)


def is_manifest_source(source: str) -> bool:
    base = posixpath.basename(source.rstrip("/"))
    if not base:
        return False
    return any(fnmatch.fnmatchcase(base, pattern) for pattern in MANIFEST_PATTERNS)


def _mount_froms(instruction: Instruction) -> List[str]:
    references: List[str] = []
    for flag in instruction.flags:
        if not flag.startswith("--mount="):
            continue
        for field in flag[len("--mount=") :].split(","):
            key, has_value, value = field.partition("=")
            if key.strip() == "from" and has_value and value.strip():
                references.append(value.strip())
    return references


def _resolve_copy_reference(
    stage: Stage,
    reference: str,
    names: Dict[str, int],
    stages: Sequence[Stage],
    line: int,
    findings: List[Finding],
) -> Optional[int]:
    if reference.isdigit():
        target = int(reference)
        if target < stage.index:
            return target
        findings.append(
            Finding(
                line,
                SEVERITY_ERROR,
                "stage-order",
                "--from={} does not refer to an earlier stage".format(reference),
            )
        )
        return None
    key = reference.lower()
    if key not in names:
        return None
    target = names[key]
    if target < stage.index:
        return target
    if target == stage.index:
        findings.append(
            Finding(
                line,
                SEVERITY_ERROR,
                "stage-order",
                "--from={} refers to the stage being defined".format(reference),
            )
        )
    else:
        later = stages[target]
        findings.append(
            Finding(
                line,
                SEVERITY_ERROR,
                "stage-order",
                "--from={} refers to stage '{}' defined later at line {}".format(
                    reference, later.name, later.line
                ),
            )
        )
    return None


def build_stage_graph(dockerfile: Dockerfile) -> Tuple[StageGraph, List[Finding]]:
    """Resolve stage references, detect invalid ordering and mark unused stages."""
    findings: List[Finding] = []
    stages = dockerfile.stages
    names: Dict[str, int] = {}
    for stage in stages:
        if stage.name is None:
            continue
        key = stage.name.lower()
        if key in names:
            first = stages[names[key]]
            findings.append(
                Finding(
                    stage.line,
                    SEVERITY_ERROR,
                    "duplicate-stage",
                    "stage name '{}' is already used at line {}".format(stage.name, first.line),
                )
            )
        else:
            names[key] = stage.index

    dependencies: List[Dependency] = []
    for stage in stages:
        key = stage.base.lower()
        if key in names:
            target = names[key]
            if target < stage.index:
                dependencies.append(Dependency(stage.index, target, "from", stage.base, stage.line))
            elif target == stage.index:
                findings.append(
                    Finding(
                        stage.line,
                        SEVERITY_ERROR,
                        "stage-order",
                        "FROM {} refers to the stage being defined".format(stage.base),
                    )
                )
            else:
                later = stages[target]
                findings.append(
                    Finding(
                        stage.line,
                        SEVERITY_ERROR,
                        "stage-order",
                        "FROM {} refers to stage '{}' defined later at line {}".format(
                            stage.base, later.name, later.line
                        ),
                    )
                )
        for instruction in stage.instructions:
            references: List[Tuple[str, str]] = []
            if instruction.keyword in ("COPY", "ADD") and instruction.external:
                for flag in instruction.flags:
                    if flag.startswith("--from="):
                        references.append(("copy", flag.split("=", 1)[1]))
            if instruction.keyword == "RUN":
                for reference in _mount_froms(instruction):
                    references.append(("mount", reference))
            for kind, reference in references:
                target = _resolve_copy_reference(
                    stage, reference, names, stages, instruction.line, findings
                )
                if target is not None:
                    dependencies.append(
                        Dependency(stage.index, target, kind, reference, instruction.line)
                    )

    final = len(stages) - 1 if stages else None
    reachable: Set[int] = set()
    if final is not None:
        stack = [final]
        reachable.add(final)
        while stack:
            current = stack.pop()
            for dependency in dependencies:
                if dependency.stage == current and dependency.target not in reachable:
                    reachable.add(dependency.target)
                    stack.append(dependency.target)
    if final is not None:
        for stage in stages:
            if stage.index in reachable:
                continue
            label = (
                "stage '{}'".format(stage.name) if stage.name else "stage {}".format(stage.index)
            )
            findings.append(
                Finding(
                    stage.line,
                    SEVERITY_WARNING,
                    "unused-stage",
                    "{} is not used by the final stage (stage {})".format(label, final),
                )
            )
    graph = StageGraph(
        dockerfile=dockerfile,
        dependencies=dependencies,
        reachable=sorted(reachable),
        final=final,
    )
    return graph, findings


def _latest_tag_findings(graph: StageGraph, findings: List[Finding]) -> None:
    internal = {dependency.stage for dependency in graph.dependencies if dependency.kind == "from"}
    for stage in graph.dockerfile.stages:
        if stage.index in internal:
            continue
        base = stage.base
        if base.lower() == "scratch" or "$" in base or "@" in base:
            continue
        last = base.rsplit("/", 1)[-1]
        if ":" not in last:
            findings.append(
                Finding(
                    stage.line,
                    SEVERITY_WARNING,
                    "latest-tag",
                    "FROM {} has no tag; pin a version or digest".format(base),
                )
            )
            continue
        tag = last.split(":", 1)[1]
        if tag == "latest":
            findings.append(
                Finding(
                    stage.line,
                    SEVERITY_WARNING,
                    "latest-tag",
                    "FROM {} uses the 'latest' tag; pin a version or digest".format(base),
                )
            )


def _add_findings(dockerfile: Dockerfile, findings: List[Finding]) -> None:
    for stage in dockerfile.stages:
        for instruction in stage.instructions:
            if instruction.keyword == "ADD":
                findings.append(
                    Finding(
                        instruction.line,
                        SEVERITY_WARNING,
                        "add-instead-of-copy",
                        "ADD fetches URLs and auto-extracts archives; use COPY for local files",
                    )
                )


def _cache_findings(dockerfile: Dockerfile, findings: List[Finding]) -> None:
    for stage in dockerfile.stages:
        anchor: Optional[Instruction] = None
        for instruction in stage.instructions:
            if instruction.keyword == "RUN" and INSTALLER_RE.search(instruction.arguments):
                anchor = instruction
                break
        if anchor is None:
            continue
        for instruction in stage.instructions:
            if instruction.line >= anchor.line:
                break
            if instruction.keyword not in ("COPY", "ADD") or instruction.external:
                continue
            local_sources = [
                source for source in instruction.sources if not REMOTE_RE.match(source)
            ]
            if not local_sources:
                continue
            if all(is_manifest_source(source) for source in local_sources):
                continue
            findings.append(
                Finding(
                    instruction.line,
                    SEVERITY_WARNING,
                    "cache-busting-order",
                    "{} runs before dependency installation at line {} and copies more than "
                    "manifests; copy manifests first so installs stay cached".format(
                        instruction.keyword, anchor.line
                    ),
                )
            )


def _secret_findings(dockerfile: Dockerfile, findings: List[Finding]) -> None:
    def check_arg(name: str, literal: bool, line: int) -> None:
        if is_secret_name(name) and literal:
            findings.append(
                Finding(
                    line,
                    SEVERITY_WARNING,
                    "secret-in-arg",
                    "ARG '{}' has a literal default credential; ARG values stay in image "
                    "history — pass it with --build-arg and no default".format(name),
                )
            )

    for assignment in dockerfile.global_args:
        check_arg(assignment.name, assignment.is_literal(), assignment.line)
    for stage in dockerfile.stages:
        for instruction in stage.instructions:
            if instruction.keyword == "ARG":
                for assignment in instruction.assignments:
                    check_arg(assignment.name, assignment.is_literal(), assignment.line)
            elif instruction.keyword == "ENV":
                for assignment in instruction.assignments:
                    if is_secret_name(assignment.name) and assignment.value:
                        findings.append(
                            Finding(
                                assignment.line,
                                SEVERITY_WARNING,
                                "secret-in-env",
                                "ENV '{}' stores a credential in the image config; read it at "
                                "runtime or use a secret mount instead".format(assignment.name),
                            )
                        )


def _user_findings(graph: StageGraph, findings: List[Finding]) -> None:
    stages = graph.dockerfile.stages
    if graph.final is None:
        return
    final = stages[graph.final]
    label = (
        "final stage '{}'".format(final.name)
        if final.name is not None
        else "final stage {}".format(final.index)
    )
    effective: Optional[str] = None
    for instruction in final.instructions:
        if instruction.keyword == "USER":
            effective = instruction.arguments.split()[0]
    if effective is None:
        findings.append(
            Finding(
                final.line,
                SEVERITY_WARNING,
                "missing-user",
                "{} has no USER instruction and runs as root".format(label),
            )
        )
        return
    user = effective.split(":", 1)[0]
    if user.startswith("$"):
        return
    if user in ("root", "0"):
        findings.append(
            Finding(
                final.line,
                SEVERITY_WARNING,
                "missing-user",
                "{} runs as root (USER {}); set a non-root user".format(label, effective),
            )
        )


def _context_findings(
    context: Optional[ContextReport], dockerfile: Dockerfile, findings: List[Finding]
) -> None:
    if context is None:
        return
    line = dockerfile.stages[0].line if dockerfile.stages else 1
    parts: List[str] = []
    if context.junk_files:
        message = "context includes {} ({})".format(
            plural(context.junk_files, "unignored junk file"), format_bytes(context.junk_bytes)
        )
        examples = ", ".join(context.junk[:3])
        if examples:
            message += " such as " + examples
        parts.append(message)
    if context.unreferenced_bytes >= BLOAT_BYTES:
        parts.append(
            "{} ({}) are not referenced by any COPY or ADD".format(
                plural(context.unreferenced_files, "context file"),
                format_bytes(context.unreferenced_bytes),
            )
        )
    if parts:
        findings.append(
            Finding(
                line,
                SEVERITY_WARNING,
                "context-bloat",
                "; ".join(parts) + "; extend .dockerignore or narrow COPY sources",
            )
        )
    if not context.has_dockerignore and context.files > 0:
        findings.append(
            Finding(
                line,
                SEVERITY_WARNING,
                "missing-dockerignore",
                "context has no .dockerignore; add one to keep secrets and build output out of "
                "the build context",
            )
        )


def analyze_findings(
    dockerfile: Dockerfile,
    context: Optional[ContextReport],
    graph: StageGraph,
    graph_findings: Sequence[Finding],
) -> List[Finding]:
    findings: List[Finding] = []
    for error in dockerfile.errors:
        findings.append(Finding(error.line, SEVERITY_ERROR, "parse-error", error.message))
    findings.extend(graph_findings)
    _latest_tag_findings(graph, findings)
    _add_findings(dockerfile, findings)
    _cache_findings(dockerfile, findings)
    _secret_findings(dockerfile, findings)
    _user_findings(graph, findings)
    _context_findings(context, dockerfile, findings)
    unique = list(dict.fromkeys(findings))
    unique.sort(key=lambda finding: (finding.line, finding.code, finding.message))
    return unique


def build_report(dockerfile: Dockerfile, context_path: str, scan_context: bool = True) -> Report:
    context = build_context_report(context_path, dockerfile) if scan_context else None
    graph, graph_findings = build_stage_graph(dockerfile)
    findings = analyze_findings(dockerfile, context, graph, graph_findings)
    return Report(
        dockerfile=dockerfile,
        context=context,
        context_path=context_path,
        graph=graph,
        findings=findings,
    )


def summarize_findings(findings: Sequence[Finding]) -> Tuple[int, int, int]:
    errors = sum(1 for finding in findings if finding.severity == SEVERITY_ERROR)
    warnings = len(findings) - errors
    return errors, warnings, len(findings)
