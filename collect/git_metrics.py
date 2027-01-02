"""Git-side metrics for clang-tidy: LOC snapshots, commits, authors, churn.

Needs a clone with full history and the clang-tidy blobs present (see
scripts/setup_llvm.sh). Writes CSVs into data/git/.

Usage: python3 -m collect.git_metrics
       python3 -m collect.git_metrics --activity-only  (from commits.csv and prs.csv)

LOC counts only code files (C/C++/ObjC/CUDA sources and headers, Python).
Docs (clang-tools-extra/docs/clang-tidy, ReleaseNotes.rst), CMake, YAML etc.
are excluded.
"""

import argparse
import collections
import csv
import datetime as dt
import os
import re
import subprocess
import sys

from collect.common import GIT_DATA, LLVM_DIR, PRS_DATA, RAW_DATA, write_csv

SRC_PATHS = ["clang-tools-extra/clang-tidy/", "clang-tools-extra/clang-tidy-vs/"]
TEST_PATHS = [
    "clang-tools-extra/test/clang-tidy/",
    "clang-tools-extra/unittests/clang-tidy/",
]
ALL_PATHS = SRC_PATHS + TEST_PATHS

CPP_EXT = {
    ".cpp",
    ".cc",
    ".cxx",
    ".c",
    ".h",
    ".hpp",
    ".hh",
    ".hxx",
    ".inc",
    ".def",
    ".m",
    ".mm",
    ".cu",
    ".ipp",
}
PY_EXT = {".py"}

# Real landing dates, verified against commit trailers (see migration_dates()).
GIT_MIGRATION = dt.date(2019, 10, 21)  # SVN -> GitHub monorepo
PR_MIGRATION = dt.date(2023, 9, 1)  # Phabricator -> GitHub pull requests

PHAB_RE = re.compile(r"reviews\.llvm\.org/D\d+|Differential Revision:\s*D\d+")
PR_RE = re.compile(r"\(#(\d+)\)\s*$")
REVIEWED_BY_RE = re.compile(r"^Reviewed By:\s*(.+)$", re.MULTILINE)
PATCH_BY_RE = re.compile(
    r"^\s*(?:Patch|Patches|Original patch)\s+by:?\s+([^<\n(]+)",
    re.MULTILINE | re.IGNORECASE,
)
AI_RE = re.compile(
    r"^(?:Assisted-by|Co-authored-by|Generated-by):.*\b(?:claude|copilot|gpt|"
    r"gemini|cursor|codex|llm|chatgpt|ai|opus|sonnet|qwen|deepseek)\b"
    r"|\b(?:ai|llm)[- ](?:assisted|generated)\b"
    r"|generated (?:with|by|using) (?:claude|copilot|chatgpt|gemini|cursor|codex|an? (?:ai|llm))",
    re.IGNORECASE | re.MULTILINE,
)
BOT_RE = re.compile(r"bot\b|\[bot\]|github-actions", re.IGNORECASE)


def git(repo, *args, input=None):
    return subprocess.run(
        ["git", "-C", repo, "-c", "mailmap.blob=HEAD:.mailmap", *args],
        capture_output=True,
        text=True,
        check=True,
        input=input,
        errors="replace",
    ).stdout


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in CPP_EXT:
        return "cpp"
    if ext in PY_EXT:
        return "py"
    return None


def renamed_to(path):
    """numstat prints renames as `a/{old => new}/f` or `old => new`."""
    path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", path)
    path = path.split(" => ")[-1]
    return path.replace("//", "/")


def area_of(path):
    return "test" if any(path.startswith(p) for p in TEST_PATHS) else "src"


def norm_name(name):
    name = re.sub(r"[!.,;:]+$", "", name.strip()).lower()
    return re.sub(r"\s+", " ", name)


# ---------------------------------------------------------------- commits ---


def read_commits(repo):
    """One record per commit touching clang-tidy code/test paths."""
    sep = "\x1e"
    fmt = sep + "%H%x1f%cI%x1f%aN%x1f%aE%x1f%cN%x1f%B%x1f"
    out = git(
        repo,
        "-c",
        "diff.renameLimit=0",
        "log",
        "--use-mailmap",
        "-M",
        "--numstat",
        f"--format={fmt}",
        "HEAD",
        "--",
        *ALL_PATHS,
    )
    commits = []
    for chunk in out.split(sep)[1:]:
        h, date, an, ae, cn, body, stat = chunk.split("\x1f")
        added = collections.Counter()
        files = 0
        for line in stat.strip().splitlines():
            parts = line.split("\t")
            if len(parts) != 3 or parts[0] == "-":
                continue
            path = renamed_to(parts[2])
            if not any(path.startswith(p) for p in ALL_PATHS):
                continue
            k = kind_of(path)
            if not k:
                continue
            files += 1
            a = area_of(path)
            added[f"{a}_add"] += int(parts[0])
            added[f"{a}_del"] += int(parts[1])
        author = norm_name(an)
        patch_by = PATCH_BY_RE.search(body)
        if patch_by:
            author = norm_name(patch_by.group(1))
        pr = PR_RE.search(body.splitlines()[0]) if body.strip() else None
        commits.append(
            dict(
                sha=h,
                date=dt.datetime.fromisoformat(date),
                author=author,
                git_author=norm_name(an),
                email=ae.lower(),
                committer=cn,
                subject=body.splitlines()[0] if body.strip() else "",
                phab=bool(PHAB_RE.search(body)),
                pr=int(pr.group(1)) if pr else None,
                svn="llvm-svn:" in body,
                ai=bool(AI_RE.search(body)),
                reviewed_by=[
                    norm_name(x)
                    for m in REVIEWED_BY_RE.findall(body)
                    for x in m.split(",")
                    if x.strip()
                ],
                code_files=files,
                **{k: added[k] for k in ("src_add", "src_del", "test_add", "test_del")},
            )
        )
    commits.sort(key=lambda c: c["date"])
    return commits


def first_llvm_commit_by_author(repo):
    """name -> date of the first commit anywhere in llvm-project."""
    out = git(repo, "log", "--use-mailmap", "--format=%cI%x1f%aN%x1f%B%x1e", "HEAD")
    first = {}
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        date, an, body = rec.split("\x1f", 2)
        m = PATCH_BY_RE.search(body)
        name = norm_name(m.group(1) if m else an)
        d = dt.datetime.fromisoformat(date)
        if name not in first or d < first[name]:
            first[name] = d
    return first


def llvm_wide_yearly(repo, since_year):
    """Whole monorepo baseline (first-parent, so imported side histories like
    MLIR/flang count once)."""
    out = git(
        repo,
        "log",
        "--first-parent",
        "--use-mailmap",
        f"--since={since_year}-01-01",
        "--format=%cI%x1f%aN%x1f%B%x1e",
        "HEAD",
    )
    per_year = collections.defaultdict(collections.Counter)
    ai = collections.Counter()
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        date, an, body = rec.split("\x1f", 2)
        m = PATCH_BY_RE.search(body)
        name = norm_name(m.group(1) if m else an)
        if BOT_RE.search(name):
            continue
        per_year[date[:4]][name] += 1
        ai[date[:4]] += bool(AI_RE.search(body))
    rows = []
    for y in sorted(y for y in per_year if int(y) >= since_year):
        c = per_year[y]
        rows.append(
            {
                "year": y,
                "date": f"{y}-01-01",
                "commits": sum(c.values()),
                "authors": len(c),
                "authors_ge5_commits": sum(1 for n in c.values() if n >= 5),
                "one_commit_authors": sum(1 for n in c.values() if n == 1),
                "ai_disclosed": ai[y],
            }
        )
    return rows


def migration_dates(commits):
    svn = [c for c in commits if c["svn"]]
    nosvn = [
        c for c in commits if not c["svn"] and c["date"].date() > dt.date(2019, 1, 1)
    ]
    phab = [c for c in commits if c["phab"]]
    prs = [c for c in commits if c["pr"]]
    return {
        "last clang-tidy commit with llvm-svn trailer": (
            svn[-1]["date"].date() if svn else None
        ),
        "first clang-tidy commit without llvm-svn trailer": (
            nosvn[0]["date"].date() if nosvn else None
        ),
        "first clang-tidy commit landed via GitHub PR (#N)": (
            prs[0]["date"].date() if prs else None
        ),
        "last clang-tidy commit with Phabricator link": (
            phab[-1]["date"].date() if phab else None
        ),
    }


def era(d):
    if d < GIT_MIGRATION:
        return "svn+phab"
    if d < PR_MIGRATION:
        return "git+phab"
    return "git+github-pr"


def commit_activity(commits, prs, since_year):
    """Attribute each commit to a GitHub login when the PR history supports it."""
    logins = {
        p["number"]: p["author"]
        for p in prs
        if p["merged"] and p["author"] not in ("", "ghost")
    }
    commits = [
        c
        for c in commits
        if int(c["date"][:4]) >= since_year and not BOT_RE.search(c["author"])
    ]
    # Older commits often have no PR. Only reuse a login when all linked
    # commits under the same normalized Git name point to that one account.
    by_name = collections.defaultdict(set)
    for c in commits:
        if c["pr"] in logins:
            by_name[c["author"]].add(logins[c["pr"]])
    aliases = {
        name: next(iter(names)) for name, names in by_name.items() if len(names) == 1
    }
    counts = collections.Counter(
        (c["date"][:7], logins.get(c["pr"]) or aliases.get(c["author"], c["author"]))
        for c in commits
    )
    return [
        {"period": month, "date": f"{month}-01", "author": author, "commits": count}
        for (month, author), count in sorted(counts.items())
    ]


def write_commit_activity(since_year=2016):
    with (
        open(f"{GIT_DATA}/commits.csv", newline="") as commits,
        open(f"{PRS_DATA}/prs.csv", newline="") as prs,
    ):
        rows = commit_activity(csv.DictReader(commits), csv.DictReader(prs), since_year)
    write_csv(f"{GIT_DATA}/commit_activity.csv", rows)


def yearly(commits, first_llvm, since_year, by="year"):
    key = (lambda d: f"{d.year}") if by == "year" else (lambda d: f"{d:%Y-%m}")
    first_ct = {}
    for c in commits:
        first_ct.setdefault(c["author"], c["date"])
    rows = collections.OrderedDict()
    groups = collections.defaultdict(list)
    for c in commits:
        if c["date"].year >= since_year:
            groups[key(c["date"])].append(c)
    for k in sorted(groups):
        cs = [c for c in groups[k] if not BOT_RE.search(c["author"])]
        per_author = collections.Counter(c["author"] for c in cs)
        new = {a for a in per_author if key(first_ct[a]) == k}
        new_to_llvm = {a for a in new if a in first_llvm and key(first_llvm[a]) == k}
        top5 = sum(n for _, n in per_author.most_common(5))
        reviewers = {r for c in cs for r in c["reviewed_by"]}
        rows[k] = {
            "period": k,
            "date": f"{k}-01-01" if by == "year" else f"{k}-01",
            "commits": len(cs),
            "authors": len(per_author),
            "new_authors": len(new),
            "new_authors_first_llvm_commit": len(new_to_llvm),
            "authors_ge5_commits": sum(1 for n in per_author.values() if n >= 5),
            "one_commit_authors": sum(1 for n in per_author.values() if n == 1),
            "top5_authors_share": round(top5 / len(cs), 3) if cs else 0,
            "via_phabricator": sum(c["phab"] for c in cs),
            "via_github_pr": sum(1 for c in cs if c["pr"]),
            "no_review_link": sum(1 for c in cs if not c["phab"] and not c["pr"]),
            "ai_disclosed": sum(c["ai"] for c in cs),
            "phab_reviewers_in_trailer": len(reviewers),
            "src_added": sum(c["src_add"] for c in cs),
            "src_deleted": sum(c["src_del"] for c in cs),
            "test_added": sum(c["test_add"] for c in cs),
            "test_deleted": sum(c["test_del"] for c in cs),
        }
    return list(rows.values())


# -------------------------------------------------------------------- LOC ---


def count_lines(text, kind):
    total = blank = comment = 0
    in_block = False
    for line in text.splitlines():
        total += 1
        s = line.strip()
        if not s:
            blank += 1
            continue
        if kind == "py":
            if s.startswith("#"):
                comment += 1
            continue
        if in_block:
            comment += 1
            if "*/" in s:
                in_block = False
            continue
        if s.startswith("//"):
            comment += 1
        elif s.startswith("/*"):
            comment += 1
            in_block = "*/" not in s[2:]
    return total, blank, comment


class BlobReader:
    def __init__(self, repo):
        self.p = subprocess.Popen(
            ["git", "-C", repo, "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.cache = {}

    def lines(self, oid, kind):
        if oid not in self.cache:
            self.p.stdin.write(oid.encode() + b"\n")
            self.p.stdin.flush()
            header = self.p.stdout.readline().split()
            size = int(header[2])
            data = self.p.stdout.read(size + 1)[:-1]
            self.cache[oid] = count_lines(data.decode("utf-8", "replace"), kind)
        return self.cache[oid]


def loc_snapshot(repo, rev, reader, paths=ALL_PATHS):
    out = git(repo, "ls-tree", "-r", rev, "--", *paths)
    acc = collections.Counter()
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        _, typ, oid = meta.split()
        k = kind_of(path)
        if typ != "blob" or not k:
            continue
        total, blank, comment = reader.lines(oid, k)
        a = area_of(path)
        acc[f"{a}_{k}_files"] += 1
        acc[f"{a}_{k}_lines"] += total
        acc[f"{a}_{k}_code"] += total - blank - comment
    return acc


def loc_monthly(repo, start=PR_MIGRATION):
    """Source LOC at each UTC month end in the PR era, up to the pinned HEAD."""
    head = git(repo, "rev-parse", "HEAD").strip()
    timestamp = int(git(repo, "show", "-s", "--format=%ct", head).strip())
    head_date = dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).date()
    reader = BlobReader(repo)
    rows = []
    with reader.p:
        while start <= head_date:
            following = (start + dt.timedelta(days=32)).replace(day=1)
            end = min(following - dt.timedelta(days=1), head_date)
            rev = head
            if following <= head_date:
                rev = git(
                    repo,
                    "rev-list",
                    "-1",
                    "--first-parent",
                    f"--before={end}T23:59:59Z",
                    head,
                ).strip()
            acc = loc_snapshot(repo, rev, reader, SRC_PATHS)
            rows.append(
                {
                    "period": start.strftime("%Y-%m"),
                    "date": end.isoformat(),
                    "commit": rev[:12],
                    "src_code": acc["src_cpp_code"] + acc["src_py_code"],
                }
            )
            start = following
    return rows


def count_checks(repo, rev):
    """Number of registered checks = CheckFactories.registerCheck calls."""
    out = git(
        repo, "grep", "-c", "registerCheck<", rev, "--", "clang-tools-extra/clang-tidy/"
    )
    return sum(int(l.rsplit(":", 1)[1]) for l in out.splitlines() if l)


def loc_yearly(repo, since_year):
    reader = BlobReader(repo)
    rows = []
    head_date = dt.date.fromisoformat(
        git(repo, "log", "-1", "--format=%cs", "HEAD").strip()
    )
    for y in range(since_year - 1, head_date.year + 1):
        end = dt.date(y + 1, 1, 1)
        label = f"end of {y}" if end <= head_date else f"HEAD ({head_date})"
        rev = git(
            repo, "rev-list", "-1", "--first-parent", f"--before={end}", "HEAD"
        ).strip()
        acc = loc_snapshot(repo, rev, reader)
        src_code = acc["src_cpp_code"] + acc["src_py_code"]
        test_code = acc["test_cpp_code"] + acc["test_py_code"]
        rows.append(
            {
                "snapshot": label,
                "year": y,
                "date": str(min(end - dt.timedelta(days=1), head_date)),
                "commit": rev[:12],
                "checks": count_checks(repo, rev),
                "src_files": acc["src_cpp_files"] + acc["src_py_files"],
                "src_lines": acc["src_cpp_lines"] + acc["src_py_lines"],
                "src_code": src_code,
                "src_cpp_code": acc["src_cpp_code"],
                "src_py_code": acc["src_py_code"],
                "test_files": acc["test_cpp_files"] + acc["test_py_files"],
                "test_lines": acc["test_cpp_lines"] + acc["test_py_lines"],
                "test_code": test_code,
                "total_lines": acc["src_cpp_lines"]
                + acc["src_py_lines"]
                + acc["test_cpp_lines"]
                + acc["test_py_lines"],
            }
        )
        sys.stderr.write(
            f"LOC {label}: src={rows[-1]['src_lines']} "
            f"test={rows[-1]['test_lines']} checks={rows[-1]['checks']}\n"
        )
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=LLVM_DIR)
    ap.add_argument("--since", type=int, default=2016)
    ap.add_argument(
        "--activity-only",
        action="store_true",
        help="rebuild the heatmap from the saved commits.csv and prs.csv without LLVM",
    )
    args = ap.parse_args()
    out = GIT_DATA
    if args.activity_only:
        write_commit_activity(args.since)
        return

    commits = read_commits(args.repo)
    sys.stderr.write(f"{len(commits)} commits touch clang-tidy code/tests\n")
    for k, v in migration_dates(commits).items():
        print(f"{k}: {v}")

    first_llvm = first_llvm_commit_by_author(args.repo)
    write_csv(f"{out}/yearly.csv", yearly(commits, first_llvm, args.since))
    write_csv(
        f"{out}/monthly.csv",
        yearly(commits, first_llvm, args.since, by="month"),
    )
    write_csv(f"{out}/loc_yearly.csv", loc_yearly(args.repo, args.since))
    write_csv(f"{out}/loc_monthly.csv", loc_monthly(args.repo))
    write_csv(f"{out}/llvm_yearly.csv", llvm_wide_yearly(args.repo, args.since))

    with open(f"{out}/commits.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sha", "date", "author", "era", "pr", "phab", "subject"])
        for c in commits:
            w.writerow(
                [
                    c["sha"][:12],
                    c["date"].date(),
                    c["author"],
                    era(c["date"].date()),
                    c["pr"] or "",
                    int(c["phab"]),
                    c["subject"],
                ]
            )
    # PRs that landed in clang-tidy code; fetch_prs adds any that search misses.
    os.makedirs(RAW_DATA, exist_ok=True)
    with open(f"{RAW_DATA}/pr_numbers.txt", "w") as f:
        f.writelines(
            f"{c['pr']}\n"
            for c in commits
            if c["pr"] and c["date"].date() >= PR_MIGRATION
        )


if __name__ == "__main__":
    main()
