#!/bin/bash
# Full refresh: llvm-project -> git metrics -> commit kinds -> GitHub PRs ->
# PR metrics -> report.
# Needs `gh` authenticated (or GH_TOKEN set).
#
# Usage: scripts/update.sh            use the pinned llvm-project revision
#        scripts/update.sh --latest   move llvm-project to the latest main first
set -euo pipefail
cd "$(dirname "$0")/.."

scripts/setup_llvm.sh "$@"
python3 -m collect.git_metrics
python3 -m collect.commit_kinds
python3 -m collect.fetch_prs
python3 -m collect.pr_metrics
python3 -m report.build
