#!/usr/bin/env python3
"""Generate the deterministic dockergraph example projects.

Usage:
    python tools/make_demo.py           # write examples/
    python tools/make_demo.py --check   # verify examples/ without writing

Every Dockerfile and sample context file is synthetic and embedded below, so
regenerating the examples never needs Docker, a registry or external tools
and always produces identical bytes.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "examples"

FILES: Dict[str, str] = {
    "clean/Dockerfile": (
        "# syntax=docker/dockerfile:1\n"
        "# Two-stage Python image with no findings.\n"
        "FROM python:3.12-slim AS builder\n"
        "WORKDIR /src\n"
        "COPY requirements.txt .\n"
        "RUN pip install --no-cache-dir --target /install -r requirements.txt\n"
        "COPY app.py .\n"
        "RUN python -m compileall -q /install app.py\n"
        "\n"
        "FROM python:3.12-slim AS runtime\n"
        "ENV PYTHONDONTWRITEBYTECODE=1\n"
        "WORKDIR /app\n"
        "COPY --from=builder /install /usr/local/lib/python3.12/site-packages\n"
        "COPY --from=builder /src/app.py app.py\n"
        "USER 10001\n"
        "EXPOSE 8080\n"
        'HEALTHCHECK --interval=30s CMD python -c "import urllib.request; '
        "urllib.request.urlopen('http://127.0.0.1:8080/health')\"\n"
        'ENTRYPOINT ["python", "app.py"]\n'
    ),
    "clean/.dockerignore": (
        "# keep caches and local secrets out of the build context\n"
        "__pycache__/\n"
        "*.pyc\n"
        ".git/\n"
        ".venv/\n"
        ".env\n"
    ),
    "clean/requirements.txt": (
        "# The example app uses only the Python standard library.\n"
        "# This file exists so the COPY-before-install pattern can be analyzed.\n"
    ),
    "clean/app.py": (
        '"""Synthetic example application served by the clean Dockerfile."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "import os\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "\n"
        "\n"
        "class Handler(BaseHTTPRequestHandler):\n"
        "    def do_GET(self) -> None:\n"
        '        healthy = self.path == "/health"\n'
        '        body = b"ok\\n" if healthy else b"dockergraph example\\n"\n'
        "        self.send_response(200 if healthy else 404)\n"
        '        self.send_header("Content-Length", str(len(body)))\n'
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        '    port = int(os.environ.get("PORT", "8080"))\n'
        '    HTTPServer(("127.0.0.1", port), Handler).serve_forever()\n'
    ),
    "issues/Dockerfile": (
        "# Deliberately flawed Dockerfile: triggers every dockergraph warning.\n"
        "ARG BASE_IMAGE=debian:latest\n"
        "ARG REGISTRY_TOKEN=not-a-real-token\n"
        "\n"
        "FROM ubuntu:latest AS unused\n"
        "RUN echo unused\n"
        "\n"
        "FROM $BASE_IMAGE AS build\n"
        "ENV DATABASE_PASSWORD=hunter2\n"
        "COPY . /src\n"
        "RUN pip install -r /src/requirements.txt\n"
        "ARG API_KEY=example-secret-value\n"
        "RUN python build.py\n"
        "\n"
        "FROM python:3.12-slim AS runtime\n"
        "ADD https://example.invalid/app.tar.gz /opt/\n"
        "COPY --from=build /src/app.py /app/app.py\n"
        "COPY --from=1 /src/site /app/site\n"
        "USER root\n"
        'CMD ["python", "/app/app.py"]\n'
    ),
    "issues/requirements.txt": "flask==3.0.0\n",
    "issues/app.py": (
        '"""Synthetic application copied into the issues example image."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "\n"
        "def main() -> None:\n"
        '    print("dockergraph issues example")\n'
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    ),
    "issues/build.py": (
        '"""Synthetic build step run by the issues example Dockerfile."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        'print("building the issues example")\n'
    ),
    "issues/.env": "DATABASE_PASSWORD=hunter2\n",
    "issues/node_modules/left-pad.js": "// synthetic junk file for the context-bloat finding\n",
    "issues/__pycache__/app.cpython-312.pyc": "synthetic bytecode cache file\n",
    "broken/Dockerfile": (
        "# Deliberately broken Dockerfile: duplicate, forward and numeric stage references.\n"
        "FROM python:3.12-slim AS builder\n"
        "RUN pip install --no-cache-dir flask\n"
        "\n"
        "FROM builder AS builder\n"
        "WORKDIR /app\n"
        "COPY --from=late /app /app\n"
        "COPY --from=5 /app /app\n"
        "COPY only-one-argument\n"
        "RUN --network=none echo ok\n"
        "\n"
        "FROM builder AS late\n"
        "COPY --from=late /app /app\n"
        "USER 10001\n"
        "FROBNICATE something\n"
    ),
}


def files() -> Dict[str, str]:
    return dict(FILES)


def main(argv: object = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the dockergraph example projects.")
    parser.add_argument(
        "--out", default=str(DEFAULT_OUT), help="output directory (default: examples/)"
    )
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args(argv)
    out = Path(args.out)
    expected = files()
    if args.check:
        stale = []
        for name in sorted(expected):
            path = out / name
            if not path.is_file() or path.read_text(encoding="utf-8") != expected[name]:
                stale.append(name)
        for path in sorted(out.rglob("*")) if out.is_dir() else []:
            if path.is_file():
                rel = path.relative_to(out).as_posix()
                if rel not in expected:
                    stale.append(rel)
        if stale:
            sys.stdout.write("examples/ is out of date: {}\n".format(", ".join(sorted(stale))))
            return 1
        sys.stdout.write("examples/ is up to date ({} files)\n".format(len(expected)))
        return 0
    for name, content in expected.items():
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    sys.stdout.write("wrote {} files to {}\n".format(len(expected), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
