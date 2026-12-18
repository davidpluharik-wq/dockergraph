"""Deterministic text and JSON rendering for dockergraph."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from dockergraph import __version__
from dockergraph.analyze import Report, format_bytes, plural, summarize_findings
from dockergraph.model import ContextReport, Dependency, Finding, Stage


def context_to_dict(context: Optional[ContextReport]) -> Optional[Dict[str, Any]]:
    if context is None:
        return None
    return {
        "path": context.path,
        "files": context.files,
        "bytes": context.file_bytes,
        "ignored_files": context.ignored_files,
        "ignored_bytes": context.ignored_bytes,
        "referenced_files": context.referenced_files,
        "referenced_bytes": context.referenced_bytes,
        "unreferenced_files": context.unreferenced_files,
        "unreferenced_bytes": context.unreferenced_bytes,
        "junk_files": context.junk_files,
        "junk_bytes": context.junk_bytes,
    }


def _stage_text(stage: Stage) -> str:
    name = stage.name if stage.name is not None else "(unnamed)"
    return "Stage {}: {}".format(stage.index, name)


def inventory_to_dict(report: Report) -> Dict[str, Any]:
    dockerfile = report.dockerfile
    return {
        "tool": "dockergraph",
        "version": __version__,
        "command": "inventory",
        "dockerfile": dockerfile.path,
        "lines": dockerfile.lines,
        "global_args": [
            {"name": assignment.name, "default": assignment.value, "line": assignment.line}
            for assignment in dockerfile.global_args
        ],
        "stages": [
            {
                "index": stage.index,
                "name": stage.name,
                "base": stage.base,
                "line": stage.line,
                "platform": stage.platform,
                "instructions": [
                    {
                        "line": instruction.line,
                        "keyword": instruction.keyword,
                        "flags": list(instruction.flags),
                        "arguments": instruction.arguments,
                        "text": instruction.text(),
                    }
                    for instruction in stage.instructions
                ],
            }
            for stage in dockerfile.stages
        ],
    }


def render_inventory(report: Report) -> str:
    dockerfile = report.dockerfile
    lines: List[str] = [
        "Dockerfile: {}".format(dockerfile.path),
        "Lines: {}".format(dockerfile.lines),
        "Global args: {}".format(len(dockerfile.global_args)),
    ]
    for assignment in dockerfile.global_args:
        if assignment.value is None:
            lines.append("- ARG {} (line {})".format(assignment.name, assignment.line))
        else:
            lines.append(
                "- ARG {}={} (line {})".format(assignment.name, assignment.value, assignment.line)
            )
    lines.append("Stages: {}".format(len(dockerfile.stages)))
    for stage in dockerfile.stages:
        lines.append("")
        base = "base {}".format(stage.base)
        if stage.platform is not None:
            base += ", platform {}".format(stage.platform)
        lines.append("{} ({}, line {})".format(_stage_text(stage), base, stage.line))
        for instruction in stage.instructions:
            lines.append("  - {} (line {})".format(instruction.text(), instruction.line))
    return "\n".join(lines) + "\n"


def graph_to_dict(report: Report) -> Dict[str, Any]:
    graph = report.graph
    stages = report.dockerfile.stages
    final = None
    if graph.final is not None:
        stage = stages[graph.final]
        final = {"index": stage.index, "name": stage.name, "line": stage.line}
    reachable = set(graph.reachable)
    return {
        "tool": "dockergraph",
        "version": __version__,
        "command": "graph",
        "dockerfile": report.dockerfile.path,
        "final": final,
        "reachable": list(graph.reachable),
        "unused": [stage.index for stage in stages if stage.index not in reachable],
        "stages": [
            {
                "index": stage.index,
                "name": stage.name,
                "base": stage.base,
                "line": stage.line,
                "used": stage.index in reachable,
            }
            for stage in stages
        ],
        "dependencies": [
            {
                "stage": dependency.stage,
                "target": dependency.target,
                "kind": dependency.kind,
                "reference": dependency.reference,
                "line": dependency.line,
            }
            for dependency in graph.dependencies
        ],
    }


def _dependency_text(dependency: Dependency) -> str:
    if dependency.kind == "from":
        via = "FROM {}".format(dependency.reference)
    elif dependency.kind == "mount":
        via = "--mount from={}".format(dependency.reference)
    else:
        via = "--from={}".format(dependency.reference)
    return "- stage {} -> stage {} via {} (line {})".format(
        dependency.stage, dependency.target, via, dependency.line
    )


def render_graph(report: Report) -> str:
    graph = report.graph
    stages = report.dockerfile.stages
    if graph.final is not None:
        final_stage = stages[graph.final]
        name = final_stage.name if final_stage.name is not None else "(unnamed)"
        final_text = "{} ({}, line {})".format(graph.final, name, final_stage.line)
    else:
        final_text = "none"
    reachable = set(graph.reachable)
    unused = [stage.index for stage in stages if stage.index not in reachable]
    lines = [
        "Stage graph: {}".format(report.dockerfile.path),
        "",
        "Final stage: {}".format(final_text),
        "Reachable stages: {} of {}".format(len(graph.reachable), len(stages)),
        "Unused stages: {}".format(", ".join(str(index) for index in unused) if unused else "none"),
        "",
        "Dependencies:",
    ]
    if not graph.dependencies:
        lines.append("none")
    for dependency in graph.dependencies:
        lines.append(_dependency_text(dependency))
    return "\n".join(lines) + "\n"


def check_to_dict(report: Report) -> Dict[str, Any]:
    errors, warnings, total = summarize_findings(report.findings)
    return {
        "tool": "dockergraph",
        "version": __version__,
        "command": "check",
        "dockerfile": report.dockerfile.path,
        "context": context_to_dict(report.context),
        "findings": [
            {
                "line": finding.line,
                "severity": finding.severity,
                "code": finding.code,
                "message": finding.message,
            }
            for finding in report.findings
        ],
        "summary": {"errors": errors, "warnings": warnings, "total": total},
    }


def render_check(report: Report) -> str:
    findings: Sequence[Finding] = report.findings
    if not findings:
        return "no findings ({}, {})\n".format(
            plural(len(report.dockerfile.stages), "stage"),
            plural(report.dockerfile.instruction_count(), "instruction"),
        )
    lines = [
        "{}:{}: {} {}: {}".format(
            report.dockerfile.path, finding.line, finding.severity, finding.code, finding.message
        )
        for finding in findings
    ]
    errors, warnings, total = summarize_findings(findings)
    lines.append(
        "{}: {}, {}".format(
            plural(total, "finding"), plural(errors, "error"), plural(warnings, "warning")
        )
    )
    return "\n".join(lines) + "\n"


def stats_to_dict(report: Report) -> Dict[str, Any]:
    dockerfile = report.dockerfile
    errors, warnings, total = summarize_findings(report.findings)
    return {
        "tool": "dockergraph",
        "version": __version__,
        "command": "stats",
        "dockerfile": dockerfile.path,
        "lines": dockerfile.lines,
        "stages": len(dockerfile.stages),
        "instructions": dockerfile.instruction_count(),
        "global_args": len(dockerfile.global_args),
        "dependencies": len(report.graph.dependencies),
        "context": context_to_dict(report.context),
        "findings": {"errors": errors, "warnings": warnings, "total": total},
    }


def render_stats(report: Report) -> str:
    dockerfile = report.dockerfile
    errors, warnings, total = summarize_findings(report.findings)
    context = report.context
    if context is None:
        context_text = "Context: unavailable ({})".format(report.context_path)
    else:
        context_text = "Context: {}: {} ({}, ignored {}, unreferenced {}, junk {})".format(
            context.path,
            plural(context.files, "file"),
            format_bytes(context.file_bytes),
            context.ignored_files,
            context.unreferenced_files,
            context.junk_files,
        )
    lines = [
        "Dockerfile stats: {}".format(dockerfile.path),
        "Lines: {}".format(dockerfile.lines),
        "Stages: {}".format(len(dockerfile.stages)),
        "Instructions: {}".format(dockerfile.instruction_count()),
        "Global args: {}".format(len(dockerfile.global_args)),
        "Dependencies: {}".format(len(report.graph.dependencies)),
        "Findings: {} ({}, {})".format(total, plural(errors, "error"), plural(warnings, "warning")),
        context_text,
    ]
    return "\n".join(lines) + "\n"
