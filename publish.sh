#!/usr/bin/env bash
# Publish dockergraph 0.1.0 to github.com/davidpluharik-wq/dockergraph.
#
# Safe to run twice: each step checks whether it already happened. It never
# force-pushes and never touches any other repository.

set -euo pipefail

cd "$(dirname "$0")"

REPO="davidpluharik-wq/dockergraph"
DESCRIPTION="Offline Dockerfile stage-graph analyzer: unused build stages, cache-busting order, secrets in ARG/ENV and build-context bloat."
TOPICS='{"names":["docker","dockerfile","container","linter","static-analysis","buildkit","security","cli"]}'
TAG="v0.1.0"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()  { printf '  ok  %s\n' "$*"; }
skip() { printf '  --  %s\n' "$*"; }

say "Checking local repository"
if [ "$(git branch --show-current)" != "main" ] || [ -n "$(git status --porcelain)" ]; then
  echo "  Publish requires main with all changes committed." >&2
  exit 1
fi
EXPECTED_REMOTE="https://github.com/$REPO.git"
if [ "$(git remote get-url --push origin)" != "$EXPECTED_REMOTE" ]; then
  echo "  Expected origin push URL: $EXPECTED_REMOTE" >&2
  exit 1
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  if [ "$(git rev-parse "$TAG^{commit}")" != "$(git rev-parse HEAD)" ]; then
    echo "  $TAG points to a different commit; review the release version before publishing." >&2
    exit 1
  fi
fi

say "Checking authentication"
LOGIN=$(gh api user --jq .login)
if [ "$LOGIN" != "davidpluharik-wq" ]; then
  echo "  Logged in as $LOGIN, expected davidpluharik-wq." >&2
  echo "  Run: gh auth login -h github.com" >&2
  exit 1
fi
ok "authenticated as $LOGIN"

say "Checking the repository exists"
if gh repo view "$REPO" >/dev/null 2>&1; then
  ok "repository exists"
else
  gh repo create "$REPO" --public --description "$DESCRIPTION"
  ok "created public repository $REPO"
fi

say "Pushing main"
git push -u origin main
ok "main pushed"

say "Setting repository metadata"
DESCRIPTION_JSON=${DESCRIPTION//\\/\\\\}
gh api -X PATCH "repos/$REPO" -f description="$DESCRIPTION_JSON" >/dev/null
ok "description set"
gh api -X PUT "repos/$REPO/topics" --input - <<<"$TOPICS" >/dev/null
ok "8 topics set"

say "Tagging $TAG"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  skip "tag $TAG already exists locally"
else
  git tag -a "$TAG" -m "dockergraph 0.1.0"
  ok "tagged $TAG"
fi
git push origin "$TAG"
ok "tag pushed"

say "Creating the release"
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1; then
  skip "release $TAG already exists"
else
  gh release create "$TAG" --verify-tag -R "$REPO" --title "dockergraph 0.1.0" --notes-file - <<'NOTES'
First release. Parses a Dockerfile offline into a stage graph, lints it for
build problems and estimates build-context bloat from `.dockerignore` and
`COPY`/`ADD` sources; zero runtime dependencies.

### What it does

- `dockergraph inventory DOCKERFILE` prints global ARGs, every stage and every
  instruction in file order.
- `dockergraph graph DOCKERFILE` resolves `FROM <stage>`, `COPY --from=` and
  `RUN --mount ...,from=` edges, marks the final stage and reports reachable
  and unused stages.
- `dockergraph check DOCKERFILE [--context DIR]` reports 12 finding codes:
  `unused-stage`, `latest-tag`, `add-instead-of-copy`, `cache-busting-order`,
  `secret-in-arg`, `secret-in-env`, `missing-user`, `context-bloat`,
  `missing-dockerignore`, `duplicate-stage`, `stage-order` and `parse-error`.
- `dockergraph stats DOCKERFILE [--context DIR]` prints line, stage,
  instruction, dependency, finding and build-context counts.
- Build-context estimate: walks the context directory without reading file
  contents, applies `.dockerignore` rules, matches `COPY`/`ADD` sources and
  measures ignored, referenced, unreferenced and junk files.
- Options `--json` (before or after the subcommand), `--context DIR` and
  `--version`.
- Exit 0 clean or completed, 1 findings reported by `check`, 2 usage, I/O or
  parse errors for commands that require a parseable Dockerfile.

### Notes

- Python 3.9+, zero runtime dependencies, MIT licensed.
- Read-only and offline: reads the Dockerfile and walks the context directory
  for file metadata only; never runs Docker, fetches images, follows
  symlinked directories or writes files.
- Deterministic synthetic example projects under `examples/`; the checked-in
  suite covers parsing, context matching, graph resolution, findings,
  rendering, the CLI and the example generator on Python 3.9, 3.11, 3.13 and
  3.14.
NOTES
  ok "release published"
fi

say "Done"
printf '  repo     https://github.com/%s\n' "$REPO"
printf '  release  https://github.com/%s/releases/tag/%s\n' "$REPO" "$TAG"
printf '  actions  https://github.com/%s/actions\n' "$REPO"
cat <<'NEXT'

Next: wait for CI to finish on Python 3.9, 3.11, 3.13 and 3.14. Once it is green,
add this line under the first heading in README.md and commit:

  [![CI](https://github.com/davidpluharik-wq/dockergraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/dockergraph/actions/workflows/ci.yml)

Only add the badge if the run passed; a red badge is worse than no badge.
NEXT
