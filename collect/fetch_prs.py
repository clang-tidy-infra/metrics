"""Fetch clang-tidy pull requests from llvm/llvm-project via `gh api graphql`.

The PR set is the union of:
  * PRs with label `clang-tidy` (auto-applied by .github/new-prs-labeler.yml),
  * PRs whose title contains `[clang-tidy` (the labeler misses some),
  * PR numbers of commits that touched clang-tidy code, written by
    collect.git_metrics to data/raw/pr_numbers.txt.

The raw PRs are cached in data/cache/prs.jsonl (one PR per line, committed).
By default only PRs updated since the cache was written are fetched: search
results come newest-updated first and paging stops at the first PR that the
cache already has in the same state. --full rebuilds the cache from scratch.

Usage: python3 -m collect.fetch_prs [--full]
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

from collect.common import CACHE_DATA, RAW_DATA

REPO = "llvm/llvm-project"
FIRST_PR_DATE = "2023-09-01"  # GitHub pull requests replaced Phabricator
PR_FIELDS = """
  number title url createdAt updatedAt closedAt mergedAt state isDraft
  author { login } authorAssociation
  additions deletions changedFiles
  mergedBy { login }
  labels(first: 20) { nodes { name } }
  reviews(first: 100) { totalCount nodes { author { login } state submittedAt } }
  comments(first: 100) { totalCount nodes { author { login } createdAt } }
"""

SEARCH_QUERY = (
    """
query($q: String!, $cursor: String, $first: Int!) {
  search(query: $q, type: ISSUE, first: $first, after: $cursor) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { """
    + PR_FIELDS
    + """ } }
  }
  rateLimit { remaining resetAt }
}
"""
)

# Search queries for the PR set; the title query is filtered by is_title_match.
LABEL_QUERY = f"repo:{REPO} is:pr label:clang-tidy"
TITLE_QUERY = f"repo:{REPO} is:pr clang-tidy in:title -label:clang-tidy"


def is_title_match(pr):
    return re.search(r"\[clang-tidy", pr["title"], re.IGNORECASE) is not None


def gh_graphql(query, attempts=5, **variables):
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is not None:
            cmd += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    for attempt in range(attempts):
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if p.returncode == 0:
            return json.loads(p.stdout)
        sys.stderr.write(f"gh failed (attempt {attempt + 1}): {p.stderr[:300]}\n")
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("gh api graphql kept failing")


def month_ranges(start, end):
    cur = start.replace(day=1)
    while cur <= end:
        nxt = (cur + dt.timedelta(days=32)).replace(day=1)
        yield cur, nxt - dt.timedelta(days=1)
        cur = nxt


def search(q, stop=None):
    """All results of a search query, or the results before the first one for
    which stop(pr) is true."""
    out, cursor, first = [], None, 50
    while True:
        try:
            d = gh_graphql(SEARCH_QUERY, attempts=2, q=q, cursor=cursor, first=first)[
                "data"
            ]
        except RuntimeError:
            if first == 5:
                raise
            first = max(5, first // 2)  # big pages time out with 502
            continue
        for pr in d["search"]["nodes"]:
            if not pr:
                continue
            if stop and stop(pr):
                return out
            out.append(pr)
        if d["search"]["issueCount"] > 1000:
            sys.stderr.write(f"WARNING: >1000 results for {q!r}, truncated\n")
        if not d["search"]["pageInfo"]["hasNextPage"]:
            return out
        cursor = d["search"]["pageInfo"]["endCursor"]


def fetch_by_numbers(numbers):
    out = []
    numbers = sorted(numbers)
    for i in range(0, len(numbers), 25):
        chunk = numbers[i : i + 25]
        body = "\n".join(
            f"  p{n}: pullRequest(number: {n}) {{ {PR_FIELDS} }}" for n in chunk
        )
        q = (
            'query { repository(owner: "llvm", name: "llvm-project") {\n'
            f"{body}\n}} }}"
        )
        d = gh_graphql(q).get("data", {}).get("repository", {}) or {}
        out += [v for v in d.values() if v]
    return out


def fetch_all(until):
    """Every PR since FIRST_PR_DATE. Searches return at most 1000 results, so
    query one creation month at a time."""
    prs = {}
    for lo, hi in month_ranges(dt.date.fromisoformat(FIRST_PR_DATE), until):
        rng = f"created:{lo}..{hi}"
        for pr in search(f"{LABEL_QUERY} {rng}"):
            prs[pr["number"]] = pr
        for pr in search(f"{TITLE_QUERY} {rng}"):
            if is_title_match(pr):
                prs[pr["number"]] = pr
        sys.stderr.write(f"{lo:%Y-%m}: {len(prs)} PRs so far\n")
    return prs


def fetch_updated(cache):
    """PRs that changed since they were cached, newest-updated first."""

    def unchanged(pr):
        old = cache.get(pr["number"])
        return old is not None and old["updatedAt"] >= pr["updatedAt"]

    updated = {}
    since = f"created:>={FIRST_PR_DATE} sort:updated-desc"
    for pr in search(f"{LABEL_QUERY} {since}", stop=unchanged):
        updated[pr["number"]] = pr
    for pr in search(f"{TITLE_QUERY} {since}", stop=unchanged):
        if is_title_match(pr):
            updated[pr["number"]] = pr
    return updated


def load_cache(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {pr["number"]: pr for pr in map(json.loads, f) if pr}


def save_cache(path, prs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.writelines(
            json.dumps(prs[n], sort_keys=True, ensure_ascii=False) + "\n"
            for n in sorted(prs)
        )
    # Age and backlog must be reproducible even if the fetch found no new PRs.
    with open(f"{path}.asof", "w") as f:
        f.write(dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds") + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="ignore the cache")
    ap.add_argument("--cache", default=f"{CACHE_DATA}/prs.jsonl")
    ap.add_argument(
        "--extra-numbers",
        default=f"{RAW_DATA}/pr_numbers.txt",
        help="file with one PR number per line; ignored if missing",
    )
    args = ap.parse_args()

    cache = {} if args.full else load_cache(args.cache)
    if cache:
        updated = fetch_updated(cache)
        new = sum(1 for n in updated if n not in cache)
        sys.stderr.write(
            f"{len(updated)} PRs changed since the cache ({new} new), "
            f"{len(cache)} cached\n"
        )
        prs = {**cache, **updated}
    else:
        prs = fetch_all(dt.datetime.now(dt.timezone.utc).date())

    if os.path.exists(args.extra_numbers):
        with open(args.extra_numbers) as f:
            extra = {int(line) for line in f if line.strip()} - prs.keys()
        sys.stderr.write(f"fetching {len(extra)} extra PRs found via git\n")
        for pr in fetch_by_numbers(extra):
            pr["_source"] = "git"
            prs[pr["number"]] = pr

    save_cache(args.cache, prs)
    sys.stderr.write(f"wrote {len(prs)} PRs to {os.path.relpath(args.cache)}\n")


if __name__ == "__main__":
    main()
