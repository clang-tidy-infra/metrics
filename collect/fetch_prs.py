"""Fetch clang-tidy pull requests from llvm/llvm-project via `gh api graphql`.

The PR set is the union of:
  * PRs with label `clang-tidy` (auto-applied by .github/new-prs-labeler.yml),
  * PRs whose title contains `[clang-tidy` (the labeler misses some),
  * PR numbers of commits that touched clang-tidy code, written by
    collect.git_metrics to data/raw/pr_numbers.txt.

Output: data/raw/prs.json (list of raw PR objects).

Usage: python3 -m collect.fetch_prs
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

from collect.common import RAW_DATA

REPO = "llvm/llvm-project"
PR_FIELDS = """
  number title url createdAt closedAt mergedAt state isDraft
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


def search_all(q):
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
        out += [n for n in d["search"]["nodes"] if n]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2023-09-01")
    ap.add_argument(
        "--until", default=dt.datetime.now(dt.timezone.utc).date().isoformat()
    )
    ap.add_argument(
        "--extra-numbers",
        default=f"{RAW_DATA}/pr_numbers.txt",
        help="file with one PR number per line; ignored if missing",
    )
    ap.add_argument("--out", default=f"{RAW_DATA}/prs.json")
    args = ap.parse_args()

    since = dt.date.fromisoformat(args.since)
    until = dt.date.fromisoformat(args.until)
    prs = {}
    for lo, hi in month_ranges(since, until):
        rng = f"created:{lo}..{hi}"
        for q in (
            f"repo:{REPO} is:pr label:clang-tidy {rng}",
            f"repo:{REPO} is:pr clang-tidy in:title -label:clang-tidy {rng}",
        ):
            for pr in search_all(q):
                if "label:clang-tidy" not in q and not re.search(
                    r"\[clang-tidy", pr["title"], re.IGNORECASE
                ):
                    continue
                prs[pr["number"]] = pr
        sys.stderr.write(f"{lo:%Y-%m}: {len(prs)} PRs so far\n")

    if os.path.exists(args.extra_numbers):
        with open(args.extra_numbers) as f:
            extra = {int(l) for l in f if l.strip()} - prs.keys()
        sys.stderr.write(f"fetching {len(extra)} extra PRs found via git\n")
        for pr in fetch_by_numbers(extra):
            pr["_source"] = "git"
            prs[pr["number"]] = pr

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(sorted(prs.values(), key=lambda p: p["number"]), f)
    sys.stderr.write(f"wrote {len(prs)} PRs to {args.out}\n")


if __name__ == "__main__":
    main()
