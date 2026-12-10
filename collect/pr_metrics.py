"""Review-load metrics for clang-tidy PRs, written to data/prs/.

Input: data/cache/prs.jsonl from collect.fetch_prs.

Definitions:
  reviewer        - a human, not the PR author, who submitted >=1 review
                    (approve / request changes / comment) on the PR.
  first response  - earliest review or comment by a human other than the author.
  core reviewer   - reviewed >= CORE_MIN PRs created in that year.
  regular reviewer - reviewed >= REGULAR_MIN PRs created in the period (month,
                    quarter or year); leaves out one-off reviews.
  top-N share     - share of all (PR, reviewer) pairs taken by the N busiest
                    reviewers, for each N in TOP_N.
PRs are bucketed by creation date.

Usage: python3 -m collect.pr_metrics
"""

import argparse
import collections
import datetime as dt
import json
import statistics

from collect.common import CACHE_DATA, PRS_DATA, write_csv

BOTS = {
    "llvmbot",
    "github-actions",
    "llvmorg-github-actions",
    "llvm-ci",
    "copilot-pull-request-reviewer",
    "Copilot",
    "dependabot",
}
CORE_MIN = 20
REGULAR_MIN = 3
# Keep in sync with TOP_N in grafana/make_dashboard.py.
TOP_N = (1, 2, 3, 5, 10)


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def login(node):
    return (node.get("author") or {}).get("login") or "ghost"


def is_bot(l):
    return l in BOTS or l.endswith("[bot]")


def pct(xs, q):
    if not xs:
        return ""
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1)


def enrich(p, now):
    a = login(p)
    p["_author"] = a
    p["_created"] = ts(p["createdAt"])
    p["_closed"] = ts(p["closedAt"])
    p["_merged"] = ts(p["mergedAt"])
    human_reviews = [
        r
        for r in p["reviews"]["nodes"]
        if login(r) != a and not is_bot(login(r)) and r["submittedAt"]
    ]
    human_comments = [
        c for c in p["comments"]["nodes"] if login(c) != a and not is_bot(login(c))
    ]
    p["_reviewers"] = {login(r) for r in human_reviews}
    p["_approvers"] = {login(r) for r in human_reviews if r["state"] == "APPROVED"}
    events = [ts(r["submittedAt"]) for r in human_reviews] + [
        ts(c["createdAt"]) for c in human_comments
    ]
    p["_first_response"] = min(events) if events else None
    p["_first_review"] = min(
        (ts(r["submittedAt"]) for r in human_reviews), default=None
    )
    p["_size"] = p["additions"] + p["deletions"]
    p["_age_days"] = ((p["_closed"] or now) - p["_created"]).total_seconds() / 86400
    return p


def bucket_rows(prs, key, start, now):
    """key(datetime) -> bucket label, start(datetime) -> ISO date of bucket start."""
    groups = collections.defaultdict(list)
    for p in prs:
        groups[key(p["_created"])].append(p)
    first_pr = {}
    for p in sorted(prs, key=lambda p: p["_created"]):
        first_pr.setdefault(p["_author"], key(p["_created"]))
    rows = []
    for k in sorted(groups):
        ps = groups[k]
        merged = [p for p in ps if p["_merged"]]
        authors = {p["_author"] for p in ps}
        reviewed = collections.Counter(r for p in ps for r in p["_reviewers"])
        core = [r for r, n in reviewed.items() if n >= CORE_MIN]
        slots = sum(reviewed.values())
        top = {n: sum(c for _, c in reviewed.most_common(n)) for n in TOP_N}
        resp_h = [
            (p["_first_response"] - p["_created"]).total_seconds() / 3600
            for p in ps
            if p["_first_response"]
        ]
        old_enough = [p for p in ps if now - p["_created"] > dt.timedelta(days=7)]
        no_resp_7d = [
            p
            for p in old_enough
            if not p["_first_response"]
            or p["_first_response"] - p["_created"] > dt.timedelta(days=7)
        ]
        ttm = [(p["_merged"] - p["_created"]).total_seconds() / 86400 for p in merged]
        rows.append(
            {
                "period": k,
                "date": start(ps[0]["_created"]),
                "opened": len(ps),
                "merged": len(merged),
                "closed_unmerged": sum(1 for p in ps if p["state"] == "CLOSED"),
                "still_open": sum(1 for p in ps if p["state"] == "OPEN"),
                "pr_authors": len(authors),
                "pr_authors_merged": len({p["_author"] for p in merged}),
                "new_pr_authors": sum(1 for a in authors if first_pr[a] == k),
                "authors_not_member": len(
                    {p["_author"] for p in ps if p["authorAssociation"] != "MEMBER"}
                ),
                "reviewers": len(reviewed),
                "core_reviewers": len(core),
                "regular_reviewers": sum(
                    1 for n in reviewed.values() if n >= REGULAR_MIN
                ),
                "prs_per_core_reviewer": round(len(ps) / len(core), 1) if core else "",
                **{
                    f"top{n}_review_share": round(top[n] / slots, 2) if slots else ""
                    for n in TOP_N
                },
                "median_first_response_h": pct(resp_h, 0.5),
                "p75_first_response_h": pct(resp_h, 0.75),
                "p90_first_response_h": pct(resp_h, 0.9),
                "p95_first_response_h": pct(resp_h, 0.95),
                "pct_no_response_7d": (
                    round(100 * len(no_resp_7d) / len(old_enough)) if old_enough else ""
                ),
                "median_days_to_merge": pct(ttm, 0.5),
                "p75_days_to_merge": pct(ttm, 0.75),
                "p90_days_to_merge": pct(ttm, 0.9),
                "p95_days_to_merge": pct(ttm, 0.95),
                "pct_merged_by_other": (
                    round(
                        100
                        * sum(
                            1
                            for p in merged
                            if (p["mergedBy"] or {}).get("login") != p["_author"]
                        )
                        / len(merged)
                    )
                    if merged
                    else ""
                ),
                "median_pr_size": pct([p["_size"] for p in ps], 0.5),
            }
        )
    return rows


def backlog(prs, now, daily=False):
    """Open PRs (and open PRs without any human review) at each month end, or
    at the start of each day with daily=True."""
    rows = []
    start = min(p["_created"] for p in prs)
    m = dt.datetime(
        start.year, start.month, start.day if daily else 1, tzinfo=dt.timezone.utc
    )
    while m <= now:
        m = (
            m + dt.timedelta(days=1)
            if daily
            else (m + dt.timedelta(days=32)).replace(day=1)
        )
        t = min(m, now)
        open_ = [
            p
            for p in prs
            if p["_created"] <= t and (not p["_closed"] or p["_closed"] > t)
        ]
        # A daily row describes the end of the day it is labeled with.
        at = (t - dt.timedelta(microseconds=1)).date() if daily else t.date()
        rows.append(
            {
                "at": at.isoformat(),
                "open": len(open_),
                "open_non_draft": sum(1 for p in open_ if not p["isDraft"]),
                "open_no_review": sum(
                    1 for p in open_ if not p["_first_review"] or p["_first_review"] > t
                ),
                "open_older_30d": sum(
                    1 for p in open_ if t - p["_created"] > dt.timedelta(days=30)
                ),
            }
        )
    return rows


def pr_table(prs):
    """One row per PR, for drill-down tables (e.g. oldest PRs without review)."""

    def iso(t):
        return t.isoformat(timespec="seconds") if t else ""

    def hours(a, b):
        return round((a - b).total_seconds() / 3600, 1) if a and b else ""

    rows = []
    for p in sorted(prs, key=lambda p: p["number"]):
        rows.append(
            {
                "number": p["number"],
                "url": p["url"],
                "title": p["title"],
                "author": p["_author"],
                "author_association": p["authorAssociation"],
                "state": p["state"],
                "draft": int(p["isDraft"]),
                "created": iso(p["_created"]),
                "first_response": iso(p["_first_response"]),
                "first_review": iso(p["_first_review"]),
                "merged": iso(p["_merged"]),
                "closed": iso(p["_closed"]),
                "hours_to_first_response": hours(p["_first_response"], p["_created"]),
                "days_to_merge": (
                    round(hours(p["_merged"], p["_created"]) / 24, 1)
                    if p["_merged"]
                    else ""
                ),
                "age_days": round(p["_age_days"], 1),
                "merged_by": (p["mergedBy"] or {}).get("login", ""),
                "reviewers": ";".join(sorted(p["_reviewers"])),
                "approvers": ";".join(sorted(p["_approvers"])),
                "additions": p["additions"],
                "deletions": p["deletions"],
            }
        )
    return rows


def reviewer_table(prs):
    per = collections.defaultdict(collections.Counter)
    for p in prs:
        y = p["_created"].year
        for r in p["_reviewers"]:
            per[r][f"{y}_reviewed"] += 1
        for r in p["_approvers"]:
            per[r][f"{y}_approved"] += 1
    years = sorted({p["_created"].year for p in prs})
    rows = []
    for r, c in per.items():
        row = {"reviewer": r, "total_reviewed": sum(c[f"{y}_reviewed"] for y in years)}
        for y in years:
            row[f"{y}_reviewed"] = c[f"{y}_reviewed"]
            row[f"{y}_approved"] = c[f"{y}_approved"]
        rows.append(row)
    rows.sort(key=lambda r: (-r["total_reviewed"], r["reviewer"]))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prs", default=f"{CACHE_DATA}/prs.jsonl")
    args = ap.parse_args()
    out = PRS_DATA
    now = dt.datetime.now(dt.timezone.utc)
    with open(args.prs) as f:
        prs = [enrich(json.loads(line), now) for line in f if line.strip()]
    write_csv(
        f"{out}/yearly.csv",
        bucket_rows(prs, lambda d: f"{d.year}", lambda d: f"{d.year}-01-01", now),
    )
    write_csv(
        f"{out}/quarterly.csv",
        bucket_rows(
            prs,
            lambda d: f"{d.year}-Q{(d.month - 1) // 3 + 1}",
            lambda d: f"{d.year}-{(d.month - 1) // 3 * 3 + 1:02}-01",
            now,
        ),
    )
    write_csv(
        f"{out}/monthly.csv",
        bucket_rows(prs, lambda d: f"{d:%Y-%m}", lambda d: f"{d:%Y-%m}-01", now),
    )
    write_csv(f"{out}/backlog_monthly.csv", backlog(prs, now))
    write_csv(f"{out}/backlog_daily.csv", backlog(prs, now, daily=True))
    write_csv(f"{out}/prs.csv", pr_table(prs))
    write_csv(f"{out}/reviewers.csv", reviewer_table(prs))

    open_now = [p for p in prs if p["state"] == "OPEN" and not p["isDraft"]]
    ages = [p["_age_days"] for p in open_now]
    print(
        f"open non-draft PRs now: {len(open_now)}; "
        f"never reviewed: {sum(1 for p in open_now if not p['_first_review'])}; "
        f"median age {statistics.median(ages):.0f}d; "
        f"older than 90d: {sum(1 for a in ages if a > 90)}"
    )


if __name__ == "__main__":
    main()
