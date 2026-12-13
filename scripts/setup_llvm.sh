#!/bin/bash
# Prepare the llvm-project submodule for metrics collection.
#
# The metrics need the full history of llvm-project, but file contents only for
# clang-tidy paths. A plain `git submodule update --init` would clone and check
# out the whole monorepo, so instead the submodule is a blobless clone with a
# sparse checkout, and `git backfill` downloads the clang-tidy blobs for all of
# history (~1 GB in total).
#
# Usage: scripts/setup_llvm.sh            check out the pinned submodule revision
#        scripts/setup_llvm.sh --latest   move the submodule to the latest main
set -euo pipefail
cd "$(dirname "$0")/.."

URL=https://github.com/llvm/llvm-project.git
SPARSE_PATHS=(
  clang-tools-extra/clang-tidy
  clang-tools-extra/test/clang-tidy
  clang-tools-extra/unittests/clang-tidy
  clang-tools-extra/clang-tidy-vs
  # Release notes and check docs: what agents read to classify commits
  # (collect.commit_kinds).
  clang-tools-extra/docs
)

if [[ $(git backfill -h 2>&1) != *"usage: git backfill"* ]]; then
  echo "error: git >= 2.49 is required for 'git backfill' ($(git --version))" >&2
  exit 1
fi

if [[ ! -e llvm-project/.git ]]; then
  rmdir llvm-project 2>/dev/null || true
  git clone --filter=blob:none --no-checkout --single-branch --branch main \
    "$URL" llvm-project
fi

git -C llvm-project fetch --quiet origin main
if [[ ${1:-} == --latest ]]; then
  rev=$(git -C llvm-project rev-parse FETCH_HEAD)
else
  # The gitlink in the index, i.e. the revision this checkout pins.
  rev=$(git ls-files --stage llvm-project | awk '{print $2}')
fi
if [[ -z $rev ]]; then
  echo "error: llvm-project is not registered as a submodule" >&2
  exit 1
fi

# backfill --sparse only understands cone-mode patterns.
git -C llvm-project sparse-checkout set --cone "${SPARSE_PATHS[@]}"
git -C llvm-project checkout --quiet --detach "$rev"
git -C llvm-project backfill --sparse
echo "llvm-project at $(git -C llvm-project log -1 --format='%h %cs %s')"
