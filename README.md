# dockergraph

[![CI](https://github.com/davidpluharik-wq/dockergraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/dockergraph/actions/workflows/ci.yml)

Offline Dockerfile stage-graph analyzer and linter. `dockergraph` parses a
documented subset of Dockerfile syntax into build stages, resolves which
stages depend on which, flags unused stages, cache-busting instruction order,
credentials in `ARG`/`ENV`, root users and other hazards, and estimates
build-context bloat from `.dockerignore` and `COPY`/`ADD` sources — without
Docker, a registry or a network connection.

## Purpose

Answer four questions about a Dockerfile and its build context without
running a build:

- Which stages exist, how do they depend on each other, which ones are
  reachable from the final stage and which are never used?
- Which instructions are likely to cause problems: missing tags, `ADD`
  instead of `COPY`, cache-busting `COPY` order, literal secrets in `ARG` or
  `ENV`, a final stage running as root, duplicate or forward stage references?
- How much of the build context is ignored, referenced, unreferenced or plain
  junk?
- What does the normalized Dockerfile inventory look like, in text or JSON?

`dockergraph` is read-only: it reads the Dockerfile and stats files in the
context directory. It never runs Docker, pulls images, reads file contents
for analysis, follows symlinked directories or writes a file.

## Problem

Dockerfiles fail in quiet ways. An earlier build stage stays in the file long
after nobody copies from it; `COPY . .` sits above `pip install`, so every
source edit reinstalls dependencies; a password is written as `ARG` default
or an `ENV` value and ends up in image history; the final stage never sets
`USER`; `ADD` is used where `COPY` was meant; and a forgotten `node_modules`
or `.env` sails into the build context because there is no `.dockerignore`.
Running `docker build` only tells you whether the build worked, not whether
the Dockerfile is wasteful or unsafe.

`dockergraph` resolves the stage graph statically, reports findings with exact
line numbers, and estimates context bloat from file metadata only.

## Features

- **Line parser** for a documented Dockerfile subset: comments, parser
  directives (`# escape=`, `# syntax=`, `# check=`), backslash or backtick
  line continuations with embedded comments, case-insensitive instructions,
  `--flag` extraction for `FROM`, `COPY`, `ADD` and `RUN`, JSON array form for
  `COPY`/`ADD`, and quoted `ARG`/`ENV` values.
- **Stage graph**: every `FROM` becomes a stage with an optional `AS` name and
  `--platform`. Dependencies are resolved from `FROM <stage>`, `COPY --from=`
  (name or 0-based index) and `RUN --mount=...,from=`. The final stage is the
  last one; unused stages are those not reachable from it.
- **Twelve finding codes** covering graph problems (`unused-stage`,
  `duplicate-stage`, `stage-order`), image hygiene (`latest-tag`,
  `add-instead-of-copy`, `cache-busting-order`, `secret-in-arg`,
  `secret-in-env`, `missing-user`), context bloat (`context-bloat`,
  `missing-dockerignore`) and malformed input (`parse-error`).
- **Build-context estimate**: walks the context directory without following
  symlinked directories, applies `.dockerignore` rules, matches `COPY`/`ADD`
  sources and counts ignored, referenced, unreferenced and junk files and
  bytes.
- **Deterministic text and `--json` output** for `inventory`, `check`, `graph`
  and `stats`; `--json` is accepted before or after the subcommand.
- **Zero runtime dependencies**, Python 3.9+, no network, no subprocesses, no
  writes.

## How it works

1. Leading `# escape=`, `# syntax=` and `# check=` directives are read; other
   comments and blank lines are dropped. Physical lines ending in an odd
   number of escape characters are joined with the next non-comment line.
2. Each logical line is split into a keyword, leading `--flag` tokens and
   arguments. Unknown instructions and malformed recognized instructions are
   recorded as parse errors; `ARG` before the first `FROM` is a global build
   argument, anything else before `FROM` is a parse error.
3. Every valid `FROM` line creates a stage. Stage references are resolved
   against stages defined earlier: `FROM <name>`, `COPY --from=<name|index>`
   and `RUN --mount` fields with `from=`. A name that is not a stage (and not a
   numeric index) is treated as an external image. References to the current
   or a later stage are `stage-order` errors; a reused stage name is a
   `duplicate-stage` error. Duplicate names resolve to the first stage.
4. Reachability is a reverse traversal from the final (last) stage over the
   resolved edges. Every stage not reached is an `unused-stage` warning.
5. Context analysis walks the context directory (by default the directory
   containing the Dockerfile, or `--context DIR`), drops the Dockerfile itself
   and `.dockerignore` as metadata, applies `.dockerignore` rules, and checks
   each remaining file against the local sources of every `COPY` and `ADD`
   (URLs and `--from=` copies are not context sources).
6. `check` reports findings sorted by `(line, code, message)` and exits 1 when
   any finding exists, including parse errors. `inventory`, `graph` and
   `stats` require a parseable Dockerfile and exit 2 otherwise.

## Requirements

- Python 3.9 or newer.
- No third-party packages. The package uses only the standard library
  (`argparse`, `dataclasses`, `fnmatch`, `json`, `os`, `pathlib`, `posixpath`,
  `re`, `sys`, `typing`).
- Works on Linux, macOS and Windows; reads UTF-8 Dockerfiles and file metadata.

## Installation

From a checkout:

```sh
python -m pip install .
```

For development, use an editable install:

```sh
python -m pip install -e .
```

Or run without installing:

```sh
python -m dockergraph --version
```

## Quick start

The repository ships three synthetic example projects under `examples/`:
`clean/` is a two-stage Python image with no findings, `issues/` is a valid
Dockerfile that triggers every warning code, and `broken/` is a Dockerfile
with graph errors and parse errors.

Check the clean example (exit 0):

```console
$ dockergraph check examples/clean/Dockerfile
no findings (2 stages, 15 instructions)
```

Inspect it in normalized form:

```console
$ dockergraph inventory examples/clean/Dockerfile
Dockerfile: examples/clean/Dockerfile
Lines: 18
Global args: 0
Stages: 2

Stage 0: builder (base python:3.12-slim, line 3)
  - WORKDIR /src (line 4)
  - COPY requirements.txt . (line 5)
  - RUN pip install --no-cache-dir --target /install -r requirements.txt (line 6)
  - COPY app.py . (line 7)
  - RUN python -m compileall -q /install app.py (line 8)

Stage 1: runtime (base python:3.12-slim, line 10)
  - ENV PYTHONDONTWRITEBYTECODE=1 (line 11)
  - WORKDIR /app (line 12)
  - COPY --from=builder /install /usr/local/lib/python3.12/site-packages (line 13)
  - COPY --from=builder /src/app.py app.py (line 14)
  - USER 10001 (line 15)
  - EXPOSE 8080 (line 16)
  - HEALTHCHECK --interval=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')" (line 17)
  - ENTRYPOINT ["python", "app.py"] (line 18)
```

Show the stage graph of the clean example:

```console
$ dockergraph graph examples/clean/Dockerfile
Stage graph: examples/clean/Dockerfile

Final stage: 1 (runtime, line 10)
Reachable stages: 2 of 2
Unused stages: none

Dependencies:
- stage 1 -> stage 0 via --from=builder (line 13)
- stage 1 -> stage 0 via --from=builder (line 14)
```

The issues example has an unused first stage and two edges into its builder:

```console
$ dockergraph graph examples/issues/Dockerfile
Stage graph: examples/issues/Dockerfile

Final stage: 2 (runtime, line 15)
Reachable stages: 2 of 3
Unused stages: 0

Dependencies:
- stage 2 -> stage 1 via --from=build (line 17)
- stage 2 -> stage 1 via --from=1 (line 18)
```

Counts and the context estimate for the issues example:

```console
$ dockergraph stats examples/issues/Dockerfile
Dockerfile stats: examples/issues/Dockerfile
Lines: 20
Stages: 3
Instructions: 16
Global args: 2
Dependencies: 2
Findings: 10 (0 errors, 10 warnings)
Context: examples/issues: 6 files (465 bytes, ignored 0, unreferenced 0, junk 2)
```

Check the issues example (exit 1; every warning code appears):

```console
$ dockergraph check examples/issues/Dockerfile
examples/issues/Dockerfile:3: warning secret-in-arg: ARG 'REGISTRY_TOKEN' has a literal default credential; ARG values stay in image history — pass it with --build-arg and no default
examples/issues/Dockerfile:5: warning context-bloat: context includes 2 unignored junk files (83 bytes) such as __pycache__/app.cpython-312.pyc, node_modules/left-pad.js; extend .dockerignore or narrow COPY sources
examples/issues/Dockerfile:5: warning latest-tag: FROM ubuntu:latest uses the 'latest' tag; pin a version or digest
examples/issues/Dockerfile:5: warning missing-dockerignore: context has no .dockerignore; add one to keep secrets and build output out of the build context
examples/issues/Dockerfile:5: warning unused-stage: stage 'unused' is not used by the final stage (stage 2)
examples/issues/Dockerfile:9: warning secret-in-env: ENV 'DATABASE_PASSWORD' stores a credential in the image config; read it at runtime or use a secret mount instead
examples/issues/Dockerfile:10: warning cache-busting-order: COPY runs before dependency installation at line 11 and copies more than manifests; copy manifests first so installs stay cached
examples/issues/Dockerfile:12: warning secret-in-arg: ARG 'API_KEY' has a literal default credential; ARG values stay in image history — pass it with --build-arg and no default
examples/issues/Dockerfile:15: warning missing-user: final stage 'runtime' runs as root (USER root); set a non-root user
examples/issues/Dockerfile:16: warning add-instead-of-copy: ADD fetches URLs and auto-extracts archives; use COPY for local files
10 findings: 0 errors, 10 warnings
```

Check the broken example (exit 1; graph errors and parse errors together):

```console
$ dockergraph check examples/broken/Dockerfile
examples/broken/Dockerfile:5: error duplicate-stage: stage name 'builder' is already used at line 2
examples/broken/Dockerfile:5: warning unused-stage: stage 'builder' is not used by the final stage (stage 2)
examples/broken/Dockerfile:7: error stage-order: --from=late refers to stage 'late' defined later at line 12
examples/broken/Dockerfile:8: error stage-order: --from=5 does not refer to an earlier stage
examples/broken/Dockerfile:9: error parse-error: COPY requires at least one source and a destination
examples/broken/Dockerfile:13: error stage-order: --from=late refers to the stage being defined
examples/broken/Dockerfile:15: error parse-error: unknown instruction 'FROBNICATE'
7 findings: 6 errors, 1 warning
```

Version:

```console
$ dockergraph --version
dockergraph 0.1.0
```

## CLI reference

```
dockergraph [--version] [--json] COMMAND ...
```

| Command | Arguments | Exit codes | Output |
| --- | --- | --- | --- |
| `inventory` | `DOCKERFILE` | 0 ok, 2 unreadable or unparseable | Global ARGs and stages with instructions |
| `check` | `DOCKERFILE` | 0 clean, 1 findings, 2 unreadable | One line per finding plus summary |
| `graph` | `DOCKERFILE` | 0 ok, 2 unreadable or unparseable | Final stage, reachable/unused stages and edges |
| `stats` | `DOCKERFILE` | 0 ok, 2 unreadable or unparseable | Line, stage, instruction, dependency, finding and context counts |

Options:

- `--context DIR` — build context directory for `check` and `stats`; defaults
  to the directory containing the Dockerfile.
- `--json` — emit JSON instead of text; accepted before or after the
  subcommand.
- `--version` — print `dockergraph 0.1.0` and exit 0.
- `-h` / `--help` — usage text.

Errors:

- Usage errors, a missing command, an unreadable file, a directory in place of
  the Dockerfile and invalid UTF-8 exit 2 with empty stdout and
  `dockergraph: <message>` on stderr.
- `inventory`, `graph` and `stats` report the first parse error as
  `dockergraph: <path>:<line>: <message>` and exit 2. `check` reports parse
  errors as findings and exits 1, so one pass shows everything wrong with a
  file.
- `duplicate-stage` and `stage-order` findings do not stop `inventory`,
  `graph` or `stats`: the Dockerfile is still parseable and `graph` shows the
  resolved graph alongside the errors `check` reports.

## Finding codes

| Code | Severity | Meaning |
| --- | --- | --- |
| `unused-stage` | warning | A stage is not reachable from the final stage through `FROM`, `COPY --from=` or `RUN --mount` edges. |
| `latest-tag` | warning | An external `FROM` image has no tag or uses `:latest`; digest-pinned, variable and `scratch` bases are not flagged. |
| `add-instead-of-copy` | warning | `ADD` is used anywhere; `ADD` also fetches URLs and auto-extracts local archives, so `COPY` is the safer default. |
| `cache-busting-order` | warning | A `COPY`/`ADD` from the context before the stage's first dependency-install `RUN` copies more than dependency manifests. |
| `secret-in-arg` | warning | `ARG` with a credential-like name has a literal default value; values are not printed. |
| `secret-in-env` | warning | `ENV` with a credential-like name has a non-empty value. |
| `missing-user` | warning | The final stage has no `USER`, or its last `USER` is `root`/`0`. |
| `context-bloat` | warning | The context contains unignored junk files, or at least 64 KiB of files not referenced by any `COPY`/`ADD`. |
| `missing-dockerignore` | warning | The context has files but no `.dockerignore`. |
| `duplicate-stage` | error | A stage name is reused (names are compared case-insensitively). |
| `stage-order` | error | `FROM`, `COPY --from=` or `RUN --mount` refers to the current stage or one defined later, or uses an out-of-range numeric index. |
| `parse-error` | error | A line could not be parsed; the message explains why. |

Findings are deduplicated and sorted by `(line, code, message)`; the summary
line counts findings, errors and warnings. Credential-like names contain
`password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `access_key`,
`private_key` or `credential` (case-insensitive), or have a `pwd`, `pass` or
`passphrase` word. Values of secret findings are never echoed, including in
JSON.

## Build-context estimate

`check` and `stats` scan the context directory (`--context DIR`, default: the
directory containing the Dockerfile) for **file metadata only**:

- The Dockerfile and `.dockerignore` are metadata and are not counted.
- Symlinked directories are not followed and not counted.
- `.dockerignore` lines: blank lines and `#` comments are skipped; a leading
  `!` re-includes; a leading `/` or any inner `/` anchors a pattern to the
  context root; a trailing `/` restricts a rule to directories; patterns
  without a slash (and without a leading `/`) match a path component anywhere
  in the tree; `*` does not cross `/`, `**` crosses directories, `?` matches
  one non-`/` character and `{a,b}` alternatives are expanded. Rules are
  applied in order and the last match wins. Unlike Docker, a negated rule can
  re-include a file inside an excluded directory without re-including the
  parent.
- `COPY` and `ADD` sources are normalized; `.` (and `/`, `./`) matches the
  whole context, URLs and `git@` references are not context sources,
  `--from=` copies are ignored, glob sources use `*`, `?` and `[...]` per path
  segment, and a plain source matches that path and everything below it.
- Remaining files no source matches are **unreferenced**. **Junk** files have
  a path component named `.git`, `.hg`, `.svn`, `__pycache__`, `.venv`,
  `venv`, `.cache`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`,
  `node_modules`, `.DS_Store` or `Thumbs.db`, or a name ending in `.pyc`,
  `.pyo`, `.swp`, `.swo` or `~`.
- `context-bloat` is reported when any junk file is present or when
  unreferenced files total at least 65,536 bytes (64 KiB). The finding lists
  up to three junk paths.
- If the context path does not exist or is not a directory, no context
  findings are produced, `stats` prints `Context: unavailable (<path>)` and
  JSON `context` is `null`.

## JSON output

Every command accepts `--json` and emits a stable-key-order object. For
example:

```json
{
  "tool": "dockergraph",
  "version": "0.1.0",
  "command": "check",
  "dockerfile": "examples/clean/Dockerfile",
  "context": {
    "path": "examples/clean",
    "files": 2,
    "bytes": 784,
    "ignored_files": 0,
    "ignored_bytes": 0,
    "referenced_files": 2,
    "referenced_bytes": 784,
    "unreferenced_files": 0,
    "unreferenced_bytes": 0,
    "junk_files": 0,
    "junk_bytes": 0
  },
  "findings": [],
  "summary": {
    "errors": 0,
    "warnings": 0,
    "total": 0
  }
}
```

`inventory` returns `global_args` (name, default, line) and `stages` (index,
name, base, line, platform and instructions with line, keyword, flags,
arguments, text). `graph` returns `final` (index, name, line), `reachable`,
`unused`, `stages` (used flag) and `dependencies` (stage, target, kind,
reference, line). `stats` returns line, stage, instruction, global-arg,
dependency, context and finding counts. Context objects always use the keys
shown above.

## Supported syntax

- **Comments and directives**: `#` comments anywhere; `# escape=\` or
  `# escape=\`` at the top of the file; `# syntax=` and `# check=` are accepted
  and ignored. Other comments before an instruction are ordinary comments.
- **Continuations**: a line whose last non-space character is an odd number of
  escape characters continues on the next non-comment line; a comment or blank
  line inside a continuation is skipped.
- **Instructions**: `ADD`, `ARG`, `CMD`, `COPY`, `ENTRYPOINT`, `ENV`, `EXPOSE`,
  `FROM`, `HEALTHCHECK`, `LABEL`, `MAINTAINER`, `ONBUILD`, `RUN`, `SHELL`,
  `STOPSIGNAL`, `USER`, `VOLUME`, `WORKDIR`; keywords are case-insensitive.
- **FROM**: `FROM [--platform=VALUE] IMAGE [AS NAME]`. `IMAGE` is kept
  verbatim; `NAME` must match `[A-Za-z][A-Za-z0-9_.-]*`. A global `ARG` before
  the first `FROM` is recorded.
- **ARG**: `ARG NAME` or `ARG NAME=VALUE`; one assignment per line. `VALUE` may
  be quoted.
- **ENV**: `ENV NAME=VALUE [NAME=VALUE ...]` or the legacy `ENV NAME VALUE`;
  quoted words keep spaces and matching outer quotes are removed.
- **COPY / ADD**: flags `--from=`, `--chown=`, `--chmod=`, `--exclude=`,
  `--keep-git-dir=`, `--checksum=` (values required), `--link` and `--parents`
  (no value); one or more sources and a destination; JSON array form
  `COPY ["source with space", "/dest"]` is accepted.
- **RUN**: flags `--mount=`, `--network=`, `--security=`, `--device=`
  (both `--flag=value` and `--mount value` forms); the command text is stored
  verbatim.
- **USER**: exactly one `user[:group]` argument.
- **Other instructions** require at least one argument and are stored
  verbatim.

## Security notes

- Read-only and offline: `dockergraph` reads the Dockerfile named on the
  command line, walks the context directory for file metadata and writes only
  to stdout and stderr. It opens no sockets, starts no subprocesses, does not
  run Docker or read context file contents, and modifies nothing.
- The Dockerfile is treated as data. Very long lines, unusual whitespace and
  invalid UTF-8 fail cleanly with exit 2 rather than exceptions.
- `check` never echoes secret values: messages mention variable names only.
  `inventory` and its JSON output, however, reproduce instruction text as
  written in the Dockerfile, so review it before sharing.
- The tool never logs credentials or contacts a registry.

## Limitations

- Static analyzer for a documented Dockerfile subset, not a full BuildKit
  parser. Heredocs (`RUN <<EOF`, `COPY <<EOF`), `# syntax=` frontend
  extensions, variable expansion in instruction arguments, multi-stage
  `--target` builds beyond the last stage, and Windows-specific path rules are
  not modeled; heredoc bodies appear as ordinary lines and usually produce
  parse errors.
- Reachability treats every dependency edge equally; it does not evaluate
  `.dockerignore` negation the same way Docker does (a later negation can
  re-include a file inside an excluded directory without the parent), does not
  model `COPY --exclude=`, and ignores symlinked directories.
- The cache-busting heuristic looks only at context copies before the first
  dependency-install `RUN` in each stage; commands and installers outside its
  built-in list (pip, npm, yarn, pnpm, go, cargo, bundler, composer, apt,
  apk, dnf, yum, gem, dotnet, maven, gradle, pipenv, poetry, mix, uv) are not
  recognized, and the manifest list is a documented set of common names.
- Secret detection is name-based and deliberately conservative about what it
  echoes; it can miss unusual variable names and can flag harmless names
  containing the listed words.
- Junk detection is name-based; a directory legitimately named `venv` or
  `node_modules` inside the context is still reported, and unreferenced bloat
  below 64 KiB is not flagged.
- The tool is not affiliated with or endorsed by Docker, Inc.

## Development

Run the test suite with the standard library only:

```sh
python -m unittest discover -s tests -t . -v
```

The checked-in test suite has 365 tests.

Other checks:

```sh
python tools/make_demo.py --check      # example projects are up to date
python scripts/check_readme.py         # README console blocks match real output
ruff check . && ruff format --check .  # lint and formatting (ruff 0.17.7)
```

Regenerate the examples after editing `tools/make_demo.py`:

```sh
python tools/make_demo.py
```

CI runs the suite on Python 3.9, 3.11, 3.13 and 3.14, plus docs and lint jobs.

## License

MIT. See [LICENSE](LICENSE).
