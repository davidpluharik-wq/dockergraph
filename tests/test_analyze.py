"""Stage graph, finding and report tests for dockergraph."""

from __future__ import annotations

import unittest

from dockergraph.analyze import (
    build_report,
    build_stage_graph,
    default_context,
    format_bytes,
    is_manifest_source,
    is_secret_name,
    load_valid_dockerfile,
    plural,
    summarize_findings,
)
from dockergraph.errors import InputError
from dockergraph.model import Dependency
from dockergraph.parser import parse_dockerfile, parse_dockerfile_text
from tests.support import ROOT, TempDirTestCase

MISSING_CONTEXT = "this-context-does-not-exist"


def parse(text):
    return parse_dockerfile_text(text, "Dockerfile")


def findings_for(text, context_path=None):
    report = build_report(parse(text), context_path or MISSING_CONTEXT)
    return report.findings


def codes(findings):
    return [finding.code for finding in findings]


def messages(findings):
    return [finding.message for finding in findings]


def only_code(findings, code):
    return [finding for finding in findings if finding.code == code]


class StageGraphTests(unittest.TestCase):
    def test_clean_two_stage_graph(self):
        text = (
            "FROM python:3.12-slim AS builder\n"
            "WORKDIR /src\n"
            "COPY requirements.txt .\n"
            "RUN pip install -r requirements.txt\n"
            "FROM python:3.12-slim AS runtime\n"
            "COPY --from=builder /install /install\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [Dependency(1, 0, "copy", "builder", 6)])
        self.assertEqual(graph.reachable, [0, 1])
        self.assertEqual(graph.final, 1)
        self.assertEqual(findings, [])

    def test_from_stage_dependency_is_case_insensitive(self):
        text = "FROM alpine:3.19 AS base\nRUN true\nFROM BASE AS final\nUSER 10001\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [Dependency(1, 0, "from", "BASE", 3)])
        self.assertEqual(findings, [])

    def test_numeric_reference_out_of_range(self):
        graph, findings = build_stage_graph(parse("FROM alpine:3.19\nCOPY --from=5 /a /b\n"))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(codes(findings), ["stage-order"])
        self.assertEqual(findings[0].message, "--from=5 does not refer to an earlier stage")
        self.assertEqual(findings[0].line, 2)
        self.assertEqual(findings[0].severity, "error")

    def test_numeric_self_reference(self):
        _, findings = build_stage_graph(parse("FROM alpine:3.19\nCOPY --from=0 /a /b\n"))
        self.assertEqual(messages(findings), ["--from=0 does not refer to an earlier stage"])

    def test_numeric_valid_reference(self):
        text = "FROM alpine:3.19 AS one\nRUN true\nFROM alpine:3.19 AS two\nCOPY --from=0 /a /b\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [Dependency(1, 0, "copy", "0", 4)])
        self.assertEqual(findings, [])

    def test_negative_reference_is_treated_as_external(self):
        text = "FROM alpine:3.19\nCOPY --from=-1 /a /b\nUSER 10001\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(findings, [])

    def test_forward_named_reference(self):
        text = "FROM alpine:3.19 AS early\nCOPY --from=late /a /b\nFROM alpine:3.19 AS late\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(
            messages(findings),
            [
                "--from=late refers to stage 'late' defined later at line 3",
                "stage 'early' is not used by the final stage (stage 1)",
            ],
        )
        self.assertEqual([finding.line for finding in findings], [2, 1])

    def test_self_named_reference(self):
        text = "FROM alpine:3.19 AS build\nCOPY --from=build /a /b\n"
        _, findings = build_stage_graph(parse(text))
        self.assertEqual(messages(findings), ["--from=build refers to the stage being defined"])

    def test_external_image_reference_is_ignored(self):
        text = (
            "FROM alpine:3.19\nCOPY --from=ghcr.io/org/tool:1 /bin/tool /bin/tool\n"
            "COPY --from=alpine:3.19 /a /b\nUSER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(findings, [])

    def test_forward_from_reference(self):
        text = "FROM late AS early\nFROM alpine:3.19 AS late\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(
            messages(findings),
            [
                "FROM late refers to stage 'late' defined later at line 2",
                "stage 'early' is not used by the final stage (stage 1)",
            ],
        )
        self.assertEqual([finding.line for finding in findings], [1, 1])
        self.assertEqual(codes(findings), ["stage-order", "unused-stage"])
        self.assertEqual(graph.reachable, [1])

    def test_self_from_reference(self):
        graph, findings = build_stage_graph(parse("FROM base AS base\n"))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(messages(findings), ["FROM base refers to the stage being defined"])
        self.assertEqual(graph.reachable, [0])

    def test_duplicate_stage_names(self):
        text = (
            "FROM alpine:3.19 AS build\n"
            "FROM alpine:3.19 AS build\n"
            "FROM build AS final\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [Dependency(2, 0, "from", "build", 3)])
        self.assertEqual(graph.reachable, [0, 2])
        self.assertEqual(
            [(finding.code, finding.line, finding.severity) for finding in findings],
            [("duplicate-stage", 2, "error"), ("unused-stage", 2, "warning")],
        )
        self.assertEqual(
            only_code(findings, "duplicate-stage")[0].message,
            "stage name 'build' is already used at line 1",
        )

    def test_duplicate_stage_names_are_case_insensitive(self):
        text = "FROM alpine:3.19 AS Build\nFROM alpine:3.19 AS build\nFROM build AS final\n"
        _, findings = build_stage_graph(parse(text))
        self.assertEqual(codes(findings), ["duplicate-stage", "unused-stage"])
        self.assertEqual(findings[0].message, "stage name 'build' is already used at line 1")

    def test_mount_from_dependency(self):
        text = (
            "FROM alpine:3.19 AS cache\n"
            "RUN true\n"
            "FROM alpine:3.19 AS app\n"
            "RUN --mount=type=cache,from=cache,target=/c echo hi\n"
            "RUN --mount type=bind,from=0,target=/src ls /src\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(
            graph.dependencies,
            [
                Dependency(1, 0, "mount", "cache", 4),
                Dependency(1, 0, "mount", "0", 5),
            ],
        )
        self.assertEqual(findings, [])

    def test_mount_forward_reference_is_stage_order(self):
        text = (
            "FROM alpine:3.19 AS app\n"
            "RUN --mount=type=cache,from=late,target=/c echo hi\n"
            "FROM alpine:3.19 AS late\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(
            only_code(findings, "stage-order")[0].message,
            "--from=late refers to stage 'late' defined later at line 3",
        )
        self.assertEqual(only_code(findings, "stage-order")[0].line, 2)

    def test_mount_without_from_is_ignored(self):
        text = "FROM alpine:3.19\nRUN --mount=type=cache,target=/root/.cache pip install .\nUSER 10001\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(findings, [])

    def test_mount_from_external_image_is_ignored(self):
        text = (
            "FROM alpine:3.19\n"
            "RUN --mount=type=bind,from=ghcr.io/org/tools:1,source=/bin,target=/bin true\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(findings, [])

    def test_add_from_counts_as_dependency(self):
        text = "FROM alpine:3.19 AS build\nRUN true\nFROM alpine:3.19 AS final\nADD --from=build /a /b\n"
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.dependencies, [Dependency(1, 0, "copy", "build", 4)])
        self.assertEqual(findings, [])

    def test_unused_stage_chain(self):
        text = (
            "FROM alpine:3.19 AS a\n"
            "FROM a AS b\n"
            "FROM alpine:3.19 AS c\n"
            "FROM c AS final\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.reachable, [2, 3])
        self.assertEqual(
            [(finding.code, finding.line) for finding in findings],
            [("unused-stage", 1), ("unused-stage", 2)],
        )
        self.assertIn("stage 'a' is not used by the final stage (stage 3)", findings[0].message)
        self.assertIn("stage 'b' is not used by the final stage (stage 3)", findings[1].message)

    def test_unnamed_unused_stage_message(self):
        _, findings = build_stage_graph(parse("FROM alpine:3.19\nFROM alpine:3.19\n"))
        self.assertEqual(messages(findings), ["stage 0 is not used by the final stage (stage 1)"])

    def test_single_stage_is_reachable(self):
        graph, findings = build_stage_graph(parse("FROM alpine:3.19\n"))
        self.assertEqual(graph.final, 0)
        self.assertEqual(graph.reachable, [0])
        self.assertEqual(findings, [])

    def test_empty_dockerfile_has_no_graph(self):
        graph, findings = build_stage_graph(parse(""))
        self.assertEqual(graph.dependencies, [])
        self.assertEqual(graph.reachable, [])
        self.assertIsNone(graph.final)
        self.assertEqual(findings, [])

    def test_transitive_reachability(self):
        text = (
            "FROM alpine:3.19 AS base\n"
            "FROM base AS mid\n"
            "FROM alpine:3.19 AS orphan\n"
            "FROM alpine:3.19 AS final\n"
            "COPY --from=mid /a /b\n"
            "USER 10001\n"
        )
        graph, findings = build_stage_graph(parse(text))
        self.assertEqual(graph.reachable, [0, 1, 3])
        self.assertEqual(codes(findings), ["unused-stage"])
        self.assertEqual(findings[0].line, 3)

    def test_dependencies_keep_instruction_order(self):
        text = (
            "FROM alpine:3.19 AS one\nRUN true\nFROM alpine:3.19 AS two\nRUN true\n"
            "FROM alpine:3.19 AS final\n"
            "COPY --from=two /a /a\n"
            "COPY --from=one /b /b\n"
            "COPY --from=0 /c /c\n"
            "USER 10001\n"
        )
        graph, _ = build_stage_graph(parse(text))
        self.assertEqual(
            [(dep.stage, dep.target, dep.reference, dep.line) for dep in graph.dependencies],
            [(2, 1, "two", 6), (2, 0, "one", 7), (2, 0, "0", 8)],
        )
        self.assertEqual([dep.kind for dep in graph.dependencies], ["copy", "copy", "copy"])

    def test_graph_findings_are_not_duplicated_by_report(self):
        text = "FROM alpine:3.19 AS early\nCOPY --from=late /a /b\nFROM alpine:3.19 AS late\n"
        findings = findings_for(text)
        self.assertEqual(codes(findings).count("stage-order"), 1)


class LatestTagTests(unittest.TestCase):
    def tag_findings(self, base):
        text = "FROM {} AS final\nUSER 10001\n".format(base)
        findings = findings_for(text)
        return only_code(findings, "latest-tag")

    def test_untagged_image_is_flagged(self):
        findings = self.tag_findings("alpine")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].message, "FROM alpine has no tag; pin a version or digest")
        self.assertEqual(findings[0].line, 1)
        self.assertEqual(findings[0].severity, "warning")

    def test_latest_tag_is_flagged(self):
        findings = self.tag_findings("alpine:latest")
        self.assertEqual(
            messages(findings),
            ["FROM alpine:latest uses the 'latest' tag; pin a version or digest"],
        )

    def test_pinned_tag_is_not_flagged(self):
        self.assertEqual(self.tag_findings("ubuntu:22.04"), [])

    def test_registry_port_without_tag_is_flagged(self):
        findings = self.tag_findings("registry.example.com:5000/team/app")
        self.assertEqual(
            messages(findings),
            ["FROM registry.example.com:5000/team/app has no tag; pin a version or digest"],
        )

    def test_registry_port_with_tag_is_not_flagged(self):
        self.assertEqual(self.tag_findings("registry.example.com:5000/team/app:1.2"), [])

    def test_digest_is_not_flagged(self):
        self.assertEqual(self.tag_findings("python@sha256:abcdef1234"), [])

    def test_scratch_is_not_flagged(self):
        self.assertEqual(self.tag_findings("scratch"), [])
        self.assertEqual(self.tag_findings("SCRATCH"), [])

    def test_variable_base_is_not_flagged(self):
        self.assertEqual(self.tag_findings("$BASE"), [])
        self.assertEqual(self.tag_findings("${REGISTRY}/team/app"), [])

    def test_uppercase_latest_tag_is_a_different_tag(self):
        self.assertEqual(self.tag_findings("alpine:Latest"), [])

    def test_internal_stage_base_is_not_flagged(self):
        text = "FROM alpine:3.19 AS build\nFROM build AS final\nUSER 10001\n"
        self.assertEqual(only_code(findings_for(text), "latest-tag"), [])

    def test_each_external_stage_is_flagged(self):
        text = "FROM alpine\nFROM debian\nUSER 10001\n"
        findings = only_code(findings_for(text), "latest-tag")
        self.assertEqual([finding.line for finding in findings], [1, 2])


class AddFindingTests(unittest.TestCase):
    def test_add_is_flagged_and_copy_is_not(self):
        text = (
            "FROM alpine:3.19\n"
            "COPY app.py /app/\n"
            "ADD https://example.com/app.tgz /opt/\n"
            "ADD local.tar.gz /opt/\n"
            "USER 10001\n"
        )
        findings = only_code(findings_for(text), "add-instead-of-copy")
        self.assertEqual([finding.line for finding in findings], [3, 4])
        self.assertEqual(findings[0].severity, "warning")
        self.assertIn("use COPY for local files", findings[0].message)

    def test_add_in_unused_stage_is_still_flagged(self):
        text = "FROM alpine:3.19 AS unused\nADD local.tar.gz /opt/\nFROM alpine:3.19\nUSER 10001\n"
        findings = only_code(findings_for(text), "add-instead-of-copy")
        self.assertEqual([finding.line for finding in findings], [2])


INSTALLERS = [
    "pip install flask",
    "pip3 install flask",
    "pip3.12 install flask",
    "python -m pip install flask",
    "python3 -m pip install flask",
    "uv pip install flask",
    "uv sync",
    "uv install flask",
    "npm ci",
    "npm install",
    "yarn",
    "yarn install",
    "yarn add lodash",
    "pnpm install",
    "go mod download",
    "go build ./...",
    "go get example.com/x",
    "cargo build --release",
    "cargo fetch",
    "cargo install ripgrep",
    "bundle install",
    "composer install",
    "pipenv install",
    "poetry install",
    "apt-get install -y curl",
    "apt install -y curl",
    "apk add curl",
    "dnf install -y curl",
    "yum install -y curl",
    "gem install bundler",
    "dotnet restore",
    "mvn package",
    "mvn install",
    "gradle build",
    "mix deps.get",
]


class CacheOrderTests(unittest.TestCase):
    def cache_findings(self, stage_body):
        text = "FROM python:3.12-slim\n" + stage_body + "USER 10001\n"
        return only_code(findings_for(text), "cache-busting-order")

    def test_manifest_copy_before_install_is_clean(self):
        text = (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY requirements.txt .\n"
            "RUN pip install -r requirements.txt\n"
            "COPY app.py .\n"
            "USER 10001\n"
        )
        self.assertEqual(findings_for(text), [])

    def test_whole_context_copy_before_install_is_flagged(self):
        findings = self.cache_findings("COPY . .\nRUN pip install .\n")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 2)
        self.assertEqual(
            findings[0].message,
            "COPY runs before dependency installation at line 3 and copies more than manifests; "
            "copy manifests first so installs stay cached",
        )

    def test_single_source_copy_before_install_is_flagged(self):
        findings = self.cache_findings("COPY app.py .\nRUN pip install flask\n")
        self.assertEqual([finding.line for finding in findings], [2])

    def test_all_manifest_sources_are_clean(self):
        self.assertEqual(
            self.cache_findings(
                "COPY requirements-dev.txt constraints.txt pyproject.toml .\nRUN pip install .\n"
            ),
            [],
        )

    def test_manifest_globs_are_clean(self):
        self.assertEqual(
            self.cache_findings(
                "COPY requirements*.txt package.json package-lock.json .\nRUN npm ci\n"
            ),
            [],
        )
        self.assertEqual(
            self.cache_findings("COPY package-lock.json package.json ./\nRUN npm ci\n"), []
        )

    def test_mixed_manifest_and_source_is_flagged(self):
        findings = self.cache_findings(
            "COPY requirements.txt app.py .\nRUN pip install -r requirements.txt\n"
        )
        self.assertEqual([finding.line for finding in findings], [2])

    def test_copy_from_another_stage_is_not_flagged(self):
        text = (
            "FROM alpine:3.19 AS tools\n"
            "RUN true\n"
            "FROM python:3.12-slim\n"
            "COPY --from=tools /bin/tool /bin/tool\n"
            "RUN pip install flask\n"
            "USER 10001\n"
        )
        self.assertEqual(only_code(findings_for(text), "cache-busting-order"), [])

    def test_copy_after_install_is_not_flagged(self):
        self.assertEqual(self.cache_findings("RUN pip install flask\nCOPY app.py .\n"), [])

    def test_add_url_before_install_is_not_flagged_for_cache(self):
        findings = findings_for(
            "FROM python:3.12-slim\nADD https://example.com/x.tgz /tmp/\nRUN pip install flask\nUSER 10001\n"
        )
        self.assertEqual(only_code(findings, "cache-busting-order"), [])
        self.assertEqual(len(only_code(findings, "add-instead-of-copy")), 1)

    def test_no_installer_means_no_finding(self):
        self.assertEqual(self.cache_findings("COPY . .\nRUN python build.py\n"), [])

    def test_installer_variants_are_detected(self):
        for command in INSTALLERS:
            with self.subTest(command=command):
                findings = self.cache_findings("COPY app.py .\nRUN {}\n".format(command))
                self.assertEqual(len(findings), 1, command)
                self.assertEqual(findings[0].line, 2)

    def test_non_installer_commands_are_not_detected(self):
        for command in (
            "echo pip install flask",
            "pip --version",
            "python -m compileall .",
            "apt-get update",
            "npm test",
            "echo npm install",
            "curl https://example.com/install.sh | sh",
            "true && echo cargo build",
            "echo uv sync",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.cache_findings("COPY app.py .\nRUN {}\n".format(command)), [])

    def test_installer_after_shell_operators_is_detected(self):
        for command in (
            "apt-get update && apt-get install -y curl",
            "true && npm ci",
            "false || pip install flask",
            "echo a; pip install flask",
            "sudo apt-get install -y curl",
        ):
            with self.subTest(command=command):
                findings = self.cache_findings("COPY app.py .\nRUN {}\n".format(command))
                self.assertEqual(len(findings), 1, command)

    def test_installer_after_run_flags_is_detected(self):
        findings = self.cache_findings(
            "COPY app.py .\nRUN --mount=type=cache,target=/root/.cache pip install .\n"
        )
        self.assertEqual(len(findings), 1)

    def test_only_first_installer_is_the_anchor(self):
        body = "RUN pip install flask\nCOPY app.py .\nRUN pip install -r requirements.txt\n"
        self.assertEqual(self.cache_findings(body), [])

    def test_copy_of_json_manifest_form_is_clean(self):
        self.assertEqual(
            self.cache_findings(
                'COPY ["requirements.txt", "package.json", "./"]\nRUN pip install .\n'
            ),
            [],
        )

    def test_manifest_name_matching_is_case_sensitive(self):
        findings = self.cache_findings("COPY Package.json .\nRUN npm ci\n")
        self.assertEqual(len(findings), 1)


class ManifestTests(unittest.TestCase):
    def test_manifest_names(self):
        for source in (
            "requirements.txt",
            "requirements-dev.txt",
            "src/requirements.txt",
            "constraints.txt",
            "pyproject.toml",
            "poetry.lock",
            "setup.py",
            "package.json",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "go.mod",
            "Cargo.lock",
            "Gemfile.lock",
            "composer.json",
            "pom.xml",
            "build.gradle.kts",
            "App.csproj",
            "global.json",
            "mix.exs",
        ):
            with self.subTest(source=source):
                self.assertTrue(is_manifest_source(source))

    def test_non_manifest_names(self):
        for source in (
            "app.py",
            "requirements",
            "requirements.txt.bak",
            "src",
            "src/",
            "",
            "package.json5",
            "Gemfile2",
            "docker-compose.yml",
            ".-",
            "Dockerfile",
        ):
            with self.subTest(source=source):
                self.assertFalse(is_manifest_source(source))


class SecretFindingTests(unittest.TestCase):
    def test_secret_name_detection(self):
        for name in (
            "DB_PASSWORD",
            "password",
            "PGPASSWORD",
            "MYSQL_PWD",
            "SSH_PASSPHRASE",
            "API_KEY",
            "APIKEY",
            "MY_APIKEY",
            "AWS_SECRET_ACCESS_KEY",
            "GITHUB_TOKEN",
            "NPM_TOKEN",
            "STRIPE_ACCESS_KEY",
            "TLS_PRIVATE_KEY",
            "DB_CREDENTIALS",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_secret_name(name))

    def test_non_secret_names(self):
        for name in (
            "PATH",
            "HOME",
            "AUTHOR",
            "LANG",
            "APP_ENV",
            "PYTHON_VERSION",
            "PASSENGER",
            "BYPASS",
            "PUBLIC_KEY",
            "KEY",
            "PORT",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_secret_name(name))

    def test_arg_literal_default_is_flagged(self):
        findings = only_code(
            findings_for("FROM alpine:3.19\nARG DB_PASSWORD=hunter2\nUSER 10001\n"),
            "secret-in-arg",
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 2)
        self.assertEqual(findings[0].severity, "warning")
        self.assertIn("ARG 'DB_PASSWORD'", findings[0].message)
        self.assertIn("--build-arg", findings[0].message)

    def test_global_arg_literal_is_flagged(self):
        findings = only_code(
            findings_for("ARG API_TOKEN=abc\nFROM alpine:3.19 AS final\nUSER 10001\n"),
            "secret-in-arg",
        )
        self.assertEqual(
            [(finding.line, finding.code) for finding in findings], [(1, "secret-in-arg")]
        )
        self.assertIn("ARG 'API_TOKEN'", findings[0].message)

    def test_arg_without_default_is_not_flagged(self):
        self.assertEqual(
            only_code(
                findings_for("FROM alpine:3.19\nARG DB_PASSWORD\nUSER 10001\n"),
                "secret-in-arg",
            ),
            [],
        )

    def test_arg_empty_default_is_not_flagged(self):
        self.assertEqual(
            only_code(
                findings_for("FROM alpine:3.19\nARG DB_PASSWORD=\nUSER 10001\n"),
                "secret-in-arg",
            ),
            [],
        )

    def test_arg_reference_default_is_not_literal(self):
        self.assertEqual(
            only_code(
                findings_for("ARG SOURCE\nFROM alpine:3.19\nARG DB_PASSWORD=$SOURCE\nUSER 10001\n"),
                "secret-in-arg",
            ),
            [],
        )

    def test_secret_values_never_appear_in_findings(self):
        text = (
            "ARG REGISTRY_TOKEN=top-secret-token\n"
            "FROM alpine:3.19\n"
            "ARG API_KEY=another-secret-key\n"
            "ENV DATABASE_PASSWORD=hunter2\n"
            "USER 10001\n"
        )
        findings = findings_for(text)
        self.assertEqual(len(findings), 3)
        rendered = repr(findings)
        for value in ("top-secret-token", "another-secret-key", "hunter2"):
            self.assertNotIn(value, rendered)

    def test_env_secret_is_flagged(self):
        findings = only_code(
            findings_for("FROM alpine:3.19\nENV API_TOKEN=abc\nUSER 10001\n"),
            "secret-in-env",
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 2)
        self.assertEqual(
            findings[0].message,
            "ENV 'API_TOKEN' stores a credential in the image config; read it at runtime or "
            "use a secret mount instead",
        )

    def test_env_empty_secret_is_not_flagged(self):
        self.assertEqual(
            only_code(
                findings_for("FROM alpine:3.19\nENV API_TOKEN=\nUSER 10001\n"),
                "secret-in-env",
            ),
            [],
        )

    def test_env_reference_to_secret_is_flagged(self):
        findings = only_code(
            findings_for("FROM alpine:3.19\nENV DATABASE_PASSWORD=$RUNTIME_SECRET\nUSER 10001\n"),
            "secret-in-env",
        )
        self.assertEqual(len(findings), 1)

    def test_env_multiple_secret_pairs_are_each_flagged(self):
        findings = only_code(
            findings_for("FROM alpine:3.19\nENV A=1 API_TOKEN=x DB_PASSWORD=y\nUSER 10001\n"),
            "secret-in-env",
        )
        self.assertEqual(
            messages(findings),
            [
                "ENV 'API_TOKEN' stores a credential in the image config; read it at runtime or "
                "use a secret mount instead",
                "ENV 'DB_PASSWORD' stores a credential in the image config; read it at runtime or "
                "use a secret mount instead",
            ],
        )
        self.assertEqual([finding.line for finding in findings], [2, 2])

    def test_non_secret_env_is_not_flagged(self):
        self.assertEqual(
            only_code(
                findings_for("FROM alpine:3.19\nENV PATH=/usr/bin PORT=8080\nUSER 10001\n"),
                "secret-in-env",
            ),
            [],
        )

    def test_legacy_env_secret_is_flagged(self):
        findings = only_code(
            findings_for("FROM alpine:3.19\nENV GITHUB_TOKEN ghp_example\nUSER 10001\n"),
            "secret-in-env",
        )
        self.assertEqual(len(findings), 1)
        self.assertNotIn("ghp_example", findings[0].message)


class UserFindingTests(unittest.TestCase):
    def user_findings(self, text):
        return only_code(findings_for(text), "missing-user")

    def test_missing_user_in_named_final_stage(self):
        findings = self.user_findings("FROM python:3.12-slim AS runtime\nRUN echo hi\n")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 1)
        self.assertEqual(
            findings[0].message, "final stage 'runtime' has no USER instruction and runs as root"
        )

    def test_missing_user_in_unnamed_final_stage(self):
        findings = self.user_findings("FROM python:3.12-slim\nRUN echo hi\n")
        self.assertEqual(
            findings[0].message, "final stage 0 has no USER instruction and runs as root"
        )

    def test_non_root_users_are_clean(self):
        for user in ("app", "app:app", "10001", "10001:10001", "nobody"):
            with self.subTest(user=user):
                self.assertEqual(self.user_findings("FROM alpine:3.19\nUSER {}\n".format(user)), [])

    def test_root_users_are_flagged(self):
        for user in ("root", "0", "root:root", "0:0", "0:1000"):
            with self.subTest(user=user):
                findings = self.user_findings("FROM alpine:3.19\nUSER {}\n".format(user))
                self.assertEqual(len(findings), 1, user)
                self.assertEqual(
                    findings[0].message,
                    "final stage 0 runs as root (USER {}); set a non-root user".format(user),
                )
                self.assertEqual(findings[0].line, 1)

    def test_last_user_wins(self):
        self.assertEqual(len(self.user_findings("FROM alpine:3.19\nUSER app\nUSER root\n")), 1)
        self.assertEqual(self.user_findings("FROM alpine:3.19\nUSER root\nUSER app\n"), [])

    def test_variable_user_is_not_judged(self):
        self.assertEqual(self.user_findings("FROM alpine:3.19\nUSER $APP_USER\n"), [])

    def test_user_in_builder_does_not_count_for_final(self):
        text = "FROM alpine:3.19 AS build\nUSER app\nFROM python:3.12-slim\nRUN echo hi\n"
        findings = self.user_findings(text)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 3)
        self.assertEqual(
            findings[0].message, "final stage 1 has no USER instruction and runs as root"
        )


class ContextFindingTests(TempDirTestCase):
    def build(self, text, name="ctx", files=None, dockerignore=None):
        context = self.tmp / name
        context.mkdir(parents=True, exist_ok=True)
        dockerfile_path = context / "Dockerfile"
        dockerfile_path.write_text(text, encoding="utf-8")
        if dockerignore is not None:
            (context / ".dockerignore").write_text(dockerignore, encoding="utf-8")
        for relative, content in (files or {}).items():
            target = context / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        dockerfile = parse_dockerfile(str(dockerfile_path))
        return build_report(dockerfile, str(context))

    def test_no_context_means_no_context_findings(self):
        findings = findings_for("FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        self.assertEqual(findings, [])

    def test_junk_triggers_bloat_with_three_examples(self):
        report = self.build(
            "FROM alpine:3.19\nCOPY . .\nUSER 10001\n",
            files={
                ".git/HEAD": "ref: refs/heads/main\n",
                "__pycache__/c.pyc": "x",
                "node_modules/a.js": "aa",
                "node_modules/b.js": "bbb",
            },
            dockerignore="",
        )
        findings = only_code(report.findings, "context-bloat")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 1)
        message = findings[0].message
        self.assertIn("context includes 4 unignored junk files", message)
        self.assertIn("such as .git/HEAD, __pycache__/c.pyc, node_modules/a.js", message)
        self.assertNotIn("node_modules/b.js", message)
        self.assertTrue(message.endswith("; extend .dockerignore or narrow COPY sources"))

    def test_ignored_junk_is_not_bloat(self):
        report = self.build(
            "FROM alpine:3.19\nCOPY . .\nUSER 10001\n",
            files={"node_modules/a.js": "aa", "app.py": "print('ok')\n"},
            dockerignore="node_modules/\n",
        )
        self.assertEqual(report.context.junk_files, 0)
        self.assertEqual(report.findings, [])

    def test_missing_dockerignore_when_files_are_present(self):
        report = self.build(
            "FROM alpine:3.19\nCOPY app.py .\nUSER 10001\n",
            files={"app.py": "print('ok')\n"},
        )
        findings = only_code(report.findings, "missing-dockerignore")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 1)
        self.assertEqual(findings[0].severity, "warning")
        self.assertEqual(
            findings[0].message,
            "context has no .dockerignore; add one to keep secrets and build output out of "
            "the build context",
        )

    def test_no_missing_dockerignore_when_only_metadata(self):
        report = self.build("FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        self.assertEqual(report.findings, [])

    def test_unreferenced_threshold_boundaries(self):
        for label, size, expected in (
            ("below", 65535, 0),
            ("at", 65536, 1),
            ("above", 65537, 1),
        ):
            with self.subTest(label=label):
                report = self.build(
                    "FROM alpine:3.19\nCOPY app.py .\nUSER 10001\n",
                    name="ctx-" + label,
                    files={"app.py": "abc", "extra.bin": "x" * size},
                    dockerignore="",
                )
                findings = only_code(report.findings, "context-bloat")
                self.assertEqual(len(findings), expected)
                if expected:
                    self.assertIn(
                        "1 context file ({}) are not referenced by any COPY or ADD".format(
                            format_bytes(size)
                        ),
                        findings[0].message,
                    )

    def test_bloat_combines_junk_and_unreferenced(self):
        report = self.build(
            "FROM alpine:3.19\nCOPY app.py .\nUSER 10001\n",
            files={
                "app.py": "abc",
                "extra.bin": "x" * 70000,
                "node_modules/x.js": "1234",
            },
            dockerignore="",
        )
        findings = only_code(report.findings, "context-bloat")
        self.assertEqual(len(findings), 1)
        message = findings[0].message
        self.assertIn("1 unignored junk file (4 bytes) such as node_modules/x.js", message)
        self.assertIn(
            "2 context files (70004 bytes) are not referenced by any COPY or ADD", message
        )
        self.assertEqual(message.count(";"), 2)

    def test_bloat_line_is_first_stage_line(self):
        text = (
            "# a leading comment\n"
            "ARG BASE=alpine:3.19\n"
            "\n"
            "FROM $BASE AS build\n"
            "COPY . .\n"
            "FROM alpine:3.19 AS final\n"
            "USER 10001\n"
        )
        report = self.build(text, files={"node_modules/x.js": "1"}, dockerignore="")
        findings = only_code(report.findings, "context-bloat")
        self.assertEqual(findings[0].line, 4)

    def test_unrecognized_context_path_still_works(self):
        report = self.build("FROM alpine:3.19\nCOPY app.py .\nUSER 10001\n", files={"app.py": "a"})
        self.assertIsNotNone(report.context)
        self.assertEqual(report.context.referenced_files, 1)


class ExampleTests(unittest.TestCase):
    def test_clean_example_has_no_findings(self):
        dockerfile = parse_dockerfile(str(ROOT / "examples" / "clean" / "Dockerfile"))
        report = build_report(dockerfile, str(ROOT / "examples" / "clean"))
        self.assertEqual(report.findings, [])
        self.assertEqual(report.graph.reachable, [0, 1])
        self.assertEqual(len(report.graph.dependencies), 2)
        self.assertEqual(report.context.files, 2)
        self.assertEqual(report.context.referenced_files, 2)
        self.assertTrue(report.context.has_dockerignore)

    def test_issues_example_triggers_every_warning(self):
        text = (ROOT / "examples" / "issues" / "Dockerfile").read_text(encoding="utf-8")
        context = str(ROOT / "examples" / "issues")
        report = build_report(parse_dockerfile_text(text, "examples/issues/Dockerfile"), context)
        self.assertEqual(len(report.findings), 10)
        self.assertEqual(summarize_findings(report.findings), (0, 10, 10))
        self.assertEqual(
            set(codes(report.findings)),
            {
                "unused-stage",
                "latest-tag",
                "add-instead-of-copy",
                "cache-busting-order",
                "secret-in-arg",
                "secret-in-env",
                "missing-user",
                "context-bloat",
                "missing-dockerignore",
            },
        )
        self.assertTrue(all(finding.severity == "warning" for finding in report.findings))
        self.assertEqual(report.graph.reachable, [1, 2])
        self.assertEqual(report.graph.final, 2)
        self.assertEqual(
            report.findings, sorted(report.findings, key=lambda f: (f.line, f.code, f.message))
        )
        rendered = repr(report.findings)
        for value in ("hunter2", "not-a-real-token", "example-secret-value"):
            self.assertNotIn(value, rendered)

    def test_broken_example_reports_graph_and_parse_errors(self):
        text = (ROOT / "examples" / "broken" / "Dockerfile").read_text(encoding="utf-8")
        context = str(ROOT / "examples" / "broken")
        report = build_report(parse_dockerfile_text(text, "examples/broken/Dockerfile"), context)
        self.assertEqual(
            [(finding.line, finding.severity, finding.code) for finding in report.findings],
            [
                (5, "error", "duplicate-stage"),
                (5, "warning", "unused-stage"),
                (7, "error", "stage-order"),
                (8, "error", "stage-order"),
                (9, "error", "parse-error"),
                (13, "error", "stage-order"),
                (15, "error", "parse-error"),
            ],
        )
        self.assertEqual(summarize_findings(report.findings), (6, 1, 7))
        self.assertEqual(report.graph.reachable, [0, 2])
        self.assertEqual(
            [(dep.stage, dep.target, dep.line) for dep in report.graph.dependencies],
            [(1, 0, 5), (2, 0, 12)],
        )


class ReportTests(TempDirTestCase):
    def test_findings_are_sorted_by_line_code_message(self):
        text = "ARG API_KEY=x\nFROM ubuntu:latest AS unused\nENV DB_PASSWORD=y\n"
        findings = findings_for(text)
        self.assertEqual(
            [(finding.line, finding.code) for finding in findings],
            [(1, "secret-in-arg"), (2, "latest-tag"), (2, "missing-user"), (3, "secret-in-env")],
        )

    def test_parse_errors_become_findings(self):
        findings = findings_for("FROM alpine:3.19\nFROB x\nUSER 10001\n")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "parse-error")
        self.assertEqual(findings[0].severity, "error")
        self.assertEqual(findings[0].line, 2)
        self.assertEqual(findings[0].message, "unknown instruction 'FROB'")

    def test_summarize_findings(self):
        self.assertEqual(summarize_findings([]), (0, 0, 0))
        findings = findings_for("FROM ubuntu:latest AS unused\nUSER root\n")
        self.assertEqual(summarize_findings(findings), (0, 2, 2))

    def test_plural_helper(self):
        self.assertEqual(plural(0, "stage"), "0 stages")
        self.assertEqual(plural(1, "stage"), "1 stage")
        self.assertEqual(plural(2, "entry", "entries"), "2 entries")
        self.assertEqual(plural(1, "entry", "entries"), "1 entry")

    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 bytes")
        self.assertEqual(format_bytes(1), "1 byte")
        self.assertEqual(format_bytes(2), "2 bytes")

    def test_default_context(self):
        self.assertEqual(default_context("Dockerfile"), ".")
        self.assertEqual(default_context("./Dockerfile"), ".")
        self.assertEqual(default_context("examples/clean/Dockerfile"), "examples/clean")
        self.assertEqual(default_context("/x/y/Dockerfile"), "/x/y")
        self.assertEqual(default_context("/Dockerfile"), "/")
        self.assertEqual(default_context("a/Dockerfile/"), "a")

    def test_load_valid_dockerfile_raises_on_first_parse_error(self):
        path = self.write("Dockerfile", "FROM alpine\nFROB\nCOPY onlyone\n")
        with self.assertRaises(InputError) as caught:
            load_valid_dockerfile(path)
        self.assertEqual(str(caught.exception), "{}:2: unknown instruction 'FROB'".format(path))

    def test_load_valid_dockerfile_allows_graph_errors(self):
        path = self.write(
            "Dockerfile",
            "FROM alpine:3.19 AS build\nFROM alpine:3.19 AS build\nFROM build AS final\nUSER 10001\n",
        )
        dockerfile = load_valid_dockerfile(path)
        self.assertEqual(len(dockerfile.stages), 3)
        self.assertEqual(dockerfile.errors, [])

    def test_build_report_without_scanning_context(self):
        dockerfile = parse("FROM alpine:3.19\nCOPY . .\nUSER 10001\n")
        report = build_report(dockerfile, str(ROOT / "examples" / "clean"), scan_context=False)
        self.assertIsNone(report.context)
        self.assertEqual(report.context_path, str(ROOT / "examples" / "clean"))
        self.assertEqual(report.findings, [])

    def test_report_exposes_graph_and_context(self):
        report = build_report(
            parse("FROM alpine:3.19\nUSER 10001\n"), MISSING_CONTEXT, scan_context=True
        )
        self.assertIsNone(report.context)
        self.assertEqual(report.graph.final, 0)
        self.assertEqual(report.findings, [])


if __name__ == "__main__":
    unittest.main()
