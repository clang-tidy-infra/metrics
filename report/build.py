"""Render data/git and data/prs into a standalone report/report.html.

Usage: python3 -m report.build
"""

import csv
import datetime as dt
import json
import os

from collect.common import GIT_DATA, PRS_DATA
from collect.pr_metrics import CORE_MIN

HERE = os.path.dirname(os.path.abspath(__file__))
TOP_REVIEWERS = 14


def rows(path):
    def num(v):
        try:
            return int(v)
        except ValueError:
            try:
                return float(v)
            except ValueError:
                return v

    with open(path) as f:
        return [
            {
                k: (num(v) if k not in ("period", "year", "at", "date") else v)
                for k, v in r.items()
            }
            for r in csv.DictReader(f)
        ]


def era(y):
    y = int(y)
    return {2019: "SVN → git", 2023: "Phab → PR"}.get(
        y, "SVN + Phab" if y < 2019 else "git + Phab" if y < 2023 else "GitHub PR"
    )


def main():
    git = rows(f"{GIT_DATA}/yearly.csv")
    llvm = rows(f"{GIT_DATA}/llvm_yearly.csv")
    loc = rows(f"{GIT_DATA}/loc_yearly.csv")
    pry = rows(f"{PRS_DATA}/yearly.csv")
    prq = rows(f"{PRS_DATA}/quarterly.csv")
    backlog = rows(f"{PRS_DATA}/backlog_monthly.csv")
    reviewers = rows(f"{PRS_DATA}/reviewers.csv")
    for r in loc:
        r["year"] = int(r["year"])

    G = {r["period"]: r for r in git}
    Lw = {r["year"]: r for r in llvm}
    P = {r["period"]: r for r in pry}
    LOC = {str(r["year"]): r for r in loc}
    years = [r["period"] for r in git]
    last = years[-1]
    ly, py = int(last), str(int(last) - 2)
    prev = str(ly - 1)

    start_2024 = next((b for b in backlog if b["at"].startswith("2024-01")), backlog[0])
    now = backlog[-1]
    review_years = sorted(P)
    top = []
    for r in reviewers[:TOP_REVIEWERS]:
        top.append(
            {
                "reviewer": r["reviewer"],
                "total": r["total_reviewed"],
                **{y: r[f"{y}_reviewed"] for y in review_years},
            }
        )

    # Reviewers who carried >= 100 PRs in some year but < 25 in the last one,
    # and the other way around.
    stepped_back = sum(
        1
        for r in reviewers
        if max(r[f"{y}_reviewed"] for y in review_years[:-1]) >= 100
        and r[f"{last}_reviewed"] < 25
    )
    stepped_up = sum(
        1
        for r in reviewers
        if r[f"{last}_reviewed"] >= 100 and r.get(f"{py}_reviewed", 0) < 25
    )

    opened, opened_prev2 = P[last]["opened"], P[py]["opened"]
    growth = f"+{round(100 * (opened / opened_prev2 - 1))}%"

    findings = [
        (
            "More PRs come in, but merges have stopped growing.",
            (
                f"PRs touching clang-tidy: {P[py]['opened']} opened in {py}, "
                f"{P[prev]['opened']} in {prev} and {opened} in {last} ({growth} in two years). "
                f"Of those, {P[py]['merged']} → {P[prev]['merged']} → {P[last]['merged']} "
                f"are merged. The difference piles up in the queue."
            ),
        ),
        (
            "The queue of open PRs doubles every year.",
            (
                f"{start_2024['open']} open PRs at the end of 2023, {now['open']} now. "
                f"{now['open_older_30d']} of them are older than 30 days and "
                f"{now['open_no_review']} have not had a single review."
            ),
        ),
        (
            "There are not more reviewers, they have rotated.",
            (
                f"People who reviewed at least {CORE_MIN} PRs in a year: "
                f"{P[py]['core_reviewers']} in {py}, {P[prev]['core_reviewers']} in {prev}, "
                f"{P[last]['core_reviewers']} in {last}. {stepped_back} reviewers who handled "
                f"100+ PRs a year earlier reviewed fewer than 25 in {last}; {stepped_up} people "
                f"took over most of the load. The three busiest reviewers account for "
                f"{round(100 * P[last]['top3_review_share'])}% of all reviews."
            ),
        ),
        (
            "The first response is fast; the long tail is the problem.",
            (
                f"Median time to the first human response is "
                f"{P[last]['median_first_response_h']} h, median time to merge "
                f"{P[last]['median_days_to_merge']} days. But {P[last]['pct_no_response_7d']}% "
                f"of {last} PRs waited a week for any response, and 10% take more than "
                f"{P[last]['p90_days_to_merge']:.0f} days to merge. About "
                f"{P[last]['pct_merged_by_other']}% of PRs are merged by someone other than "
                f"the author (no commit access), which is one more task for reviewers."
            ),
        ),
        (
            f"The move to GitHub brought clang-tidy few new authors; the jump came only in {last}.",
            (
                f"LLVM as a whole went from {Lw['2019']['authors']} to {Lw[last]['authors']} "
                f"commit authors (2019 → {last}); clang-tidy from {G['2019']['authors']} to "
                f"{G[last]['authors']}. In {last}, {P[last]['pr_authors']} people opened "
                f"clang-tidy PRs ({P[prev]['pr_authors']} in {prev}), but only "
                f"{P[last]['pr_authors_merged']} have at least one merged. The jump coincides "
                f"with AI assistants: {Lw[last]['ai_disclosed']:,} LLVM commits in {last} carry "
                f"an Assisted-by or Co-authored-by AI trailer ({Lw[prev]['ai_disclosed']} in {prev})."
            ),
        ),
        (
            "The code grows steadily, and every new check stays to be maintained.",
            (
                f"Checks: {LOC['2016']['checks']} → {LOC[last]['checks']}. Lines of code "
                f"without comments: {LOC['2016']['src_code'] // 1000}k → "
                f"{LOC[last]['src_code'] // 1000}k in sources and "
                f"{LOC['2016']['test_code'] // 1000}k → {LOC[last]['test_code'] // 1000}k "
                f"in tests (2016 → {last})."
            ),
        ),
    ]

    summary = []
    for y in years:
        g, lw, lc, p = G[y], Lw.get(y, {}), LOC.get(y, {}), P.get(y, {})
        summary.append(
            {
                "y": y,
                "era": era(y),
                "checks": lc.get("checks"),
                "src_lines": lc.get("src_lines"),
                "test_lines": lc.get("test_lines"),
                "commits": g["commits"],
                "src_added": g["src_added"],
                "test_added": g["test_added"],
                "authors": g["authors"],
                "new_authors": g["new_authors"],
                "llvm_authors": lw.get("authors"),
                "pr_opened": p.get("opened"),
                "pr_merged": p.get("merged"),
                "pr_authors": p.get("pr_authors"),
                "pr_authors_merged": p.get("pr_authors_merged"),
                "ttm": p.get("median_days_to_merge"),
                "noresp": p.get("pct_no_response_7d"),
            }
        )

    data = {
        "generated": dt.datetime.now(dt.timezone.utc).date().isoformat(),
        "core_min": CORE_MIN,
        "tiles": {
            "open_now": now["open"],
            "open_start_2024": start_2024["open"],
            "open_old30": now["open_older_30d"],
            "year": ly,
            "opened": opened,
            "opened_prev2": opened_prev2,
            "opened_growth": growth,
            "core": P[last]["core_reviewers"],
            "core_prev": P[prev]["core_reviewers"],
            "top3": P[last]["top3_review_share"],
        },
        "findings": findings,
        "pr_quarterly": prq,
        "pr_yearly": pry,
        "backlog": backlog,
        "reviewers": top,
        "review_years": review_years,
        "git_yearly": git,
        "llvm_yearly": llvm,
        "loc": [r for r in loc if r["year"] >= int(years[0])],
        "summary": summary,
        "timeline": [
            (
                "Oct 21, 2019",
                (
                    "SVN → git: the llvm-project monorepo moves to GitHub; reviews stay on "
                    "Phabricator. The last clang-tidy commit with an llvm-svn trailer is from "
                    "Oct 17, 2019."
                ),
            ),
            ("Jan 2022", "Bugs move from Bugzilla to GitHub Issues."),
            (
                "Sep 1, 2023",
                (
                    "Reviews move from Phabricator to GitHub pull requests. The first PR "
                    "labeled clang-tidy (#65189) is opened on Sep 1, the first commit through "
                    "a PR lands on Sep 3."
                ),
            ),
            (
                "Jan 16, 2026",
                (
                    "LLVM AI tool policy (llvm/docs/AIToolPolicy.md): a human in the loop and "
                    "mandatory disclosure, usually an Assisted-by trailer."
                ),
            ),
        ],
        "caveats": [
            (
                "Lines of code: only .cpp/.h/.c/.inc/.def/.m/.mm/.cu/.py files in clang-tidy/, "
                "clang-tidy-vs/, test/clang-tidy/ and unittests/clang-tidy/. Documentation, "
                "release notes, CMake and YAML are not counted. Comments are stripped with a "
                "simple heuristic (// and /* */, # in Python)."
            ),
            (
                "Commits: only those changing these paths; documentation-only commits are not "
                "counted. Added and deleted lines use rename detection, otherwise the test "
                "moves in 2019 and 2022 would add 60–90 thousand phantom lines."
            ),
            (
                "Authors: names after .mailmap. Before 2019, if a commit message says "
                "'Patch by X', X is the author. Names from 'Patch by' are not normalized "
                "through .mailmap, so some people may be counted twice."
            ),
            (
                "PRs: the clang-tidy label, plus '[clang-tidy' in the title, plus PR numbers "
                "from commit messages. This includes PRs that only change clang-tidy docs."
            ),
            (
                "A reviewer is someone who submitted a review, not just a comment in the "
                "thread. The first response is any review or comment by someone other than "
                "the author and bots (llvmbot, github-actions, llvm-ci)."
            ),
            (
                "'Merged' and 'authors with a merged PR' are undercounted for the last months: "
                "some of those PRs are still in progress."
            ),
            (
                "Phabricator era: there is no data on open or abandoned reviews, only on "
                "landed commits that link to reviews.llvm.org. That is why PR metrics start "
                "in September 2023."
            ),
            (
                "AI trailers: a regular expression over Assisted-by, Co-authored-by and "
                "'generated with'. This is a lower bound, many contributors do not disclose. "
                "A coincidence in time does not imply causation."
            ),
        ],
    }
    with open(os.path.join(HERE, "template.html")) as f:
        html = f.read().replace("__DATA__", json.dumps(data, ensure_ascii=False))
    out = os.path.join(HERE, "report.html")
    with open(out, "w") as f:
        f.write(html)
    print(f"wrote {os.path.relpath(out)}")


if __name__ == "__main__":
    main()
