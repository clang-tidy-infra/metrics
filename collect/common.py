"""Paths and helpers shared by the collection scripts."""

import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LLVM_DIR = os.path.join(ROOT, "llvm-project")
DATA_DIR = os.path.join(ROOT, "data")
GIT_DATA = os.path.join(DATA_DIR, "git")  # from llvm-project history
PRS_DATA = os.path.join(DATA_DIR, "prs")  # from the GitHub API
CACHE_DATA = os.path.join(DATA_DIR, "cache")  # raw API responses, committed
RAW_DATA = os.path.join(DATA_DIR, "raw")  # intermediate files, not committed


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    sys.stderr.write(f"wrote {os.path.relpath(path, ROOT)}\n")
