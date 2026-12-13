"""What each clang-tidy commit does: a new check, a feature, a false positive,
false negative or other bug fix, a change users do not see, a revert, or
something else. AI agents classify the commits (prompts/classify-commits.md and
prompts/classify-batch.md, for any coding agent); this module hands out the
work, checks what comes back and turns it into monthly counts.

data/git/commit_kinds.csv has one row per classified commit of
data/git/commits.csv: sha, kind, checks. Nothing but `merge` writes it, so
classifications survive the daily refresh; newer commits count as
unclassified until agents get to them.

Usage:
  python3 -m collect.commit_kinds               write data/git/commit_kinds_monthly.csv
  python3 -m collect.commit_kinds todo          count the unclassified commits
  python3 -m collect.commit_kinds batches DIR   write them to DIR/batch-NNN.txt for agents
  python3 -m collect.commit_kinds check FILE    check an agent's answer for DIR/batch-NNN.txt,
                                                writing nothing; agents run this one
  python3 -m collect.commit_kinds merge DIR     check the agents' DIR/batch-NNN.csv and
                                                add them to commit_kinds.csv

Needs the llvm-project clone (scripts/setup_llvm.sh) for `batches` only.
"""

import argparse
import collections
import csv
import glob
import os
import re
import subprocess
import sys

from collect.common import GIT_DATA, LLVM_DIR, ROOT, write_csv

# Keep in sync with the definitions in prompts/classify-batch.md and the
# dashboard panel in grafana/make_dashboard.py.
KINDS = ("new-check", "feature", "fp", "fn", "bug", "nfc", "revert", "other")
COMMITS = os.path.join(GIT_DATA, "commits.csv")
KINDS_CSV = os.path.join(GIT_DATA, "commit_kinds.csv")
FIELDS = ["sha", "kind", "checks"]
CHECK_NAME = re.compile(r"[a-z0-9][\w.-]*-[\w.-]+")
# Before #214351 the release notes were ReleaseNotes.rst.
RELEASE_NOTES = "clang-tools-extra/docs/ReleaseNotes.*"
# A diff this large is a release branch reset or a rename, not this commit's note.
MAX_NOTE_LINES = 40
TRAILER = re.compile(
    r"(Differential Revision|Reviewed By|Reviewers|Subscribers|Tags|"
    r"Signed-off-by|Co-authored-by|llvm-svn|git-svn-id|Patch by):",
    re.IGNORECASE,
)


def read_commits():
    with open(COMMITS, newline="") as f:
        return list(csv.DictReader(f))


def read_kinds():
    if not os.path.exists(KINDS_CSV):
        return {}
    with open(KINDS_CSV, newline="") as f:
        return {r["sha"]: r for r in csv.DictReader(f)}


def unclassified():
    kinds = read_kinds()
    return [c for c in read_commits() if c["sha"] not in kinds]


def git(*args):
    # Some SVN-era commits have Latin-1 bytes in their diffs.
    return subprocess.run(
        ["git", "-C", LLVM_DIR, *args],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
    ).stdout


def dossier(c):
    """Everything an agent needs to classify one commit, as text."""
    body = git("show", "-s", "--format=%b", c["sha"])
    # Trailers and the "-----" rule of GitHub squash messages say nothing.
    body = [
        l
        for l in body.strip().splitlines()
        if not TRAILER.match(l.strip()) and not re.fullmatch(r"\s*-{3,}\s*", l)
    ]
    while body and not body[-1].strip():
        body.pop()
    files = git(
        "show", "--format=", "--name-status", c["sha"], "--", "clang-tools-extra/"
    ).splitlines()
    notes = [
        l
        for l in git(
            "show", "--format=", "--unified=0", c["sha"], "--", RELEASE_NOTES
        ).splitlines()
        if l[:1] in "+-" and not l.startswith(("+++", "---"))
    ]
    pr = f"  PR #{c['pr']}" if c["pr"] else ""
    out = [f"=== {c['sha']}  {c['date']}  {c['author']}{pr}", c["subject"]]
    out += [f"  {l}" for l in body[:20]]
    if len(body) > 20:
        out.append(f"  ... {len(body) - 20} more lines")
    out.append("files:")
    out += [f"  {l}" for l in files[:30]]
    if len(files) > 30:
        out.append(f"  ... {len(files) - 30} more files")
    if len(notes) > MAX_NOTE_LINES:
        out.append(f"release notes: {len(notes)} lines changed, a reset or rename")
    elif notes:
        out.append("release notes:")
        out += [f"  {l}" for l in notes]
    return "\n".join(out) + "\n"


def batches(out_dir, size):
    todo = unclassified()
    os.makedirs(out_dir, exist_ok=True)
    for i in range(0, len(todo), size):
        path = os.path.join(out_dir, f"batch-{i // size + 1:03}.txt")
        with open(path, "w") as f:
            f.writelines(dossier(c) + "\n" for c in todo[i : i + size])
    n = (len(todo) + size - 1) // size
    print(f"{len(todo)} unclassified commits in {n} batches in {out_dir}")


def check_batch(txt, known):
    """The rows of the agent's answer for one batch, or the reasons to reject it."""
    with open(txt) as f:
        expected = re.findall(r"^=== (\w+)", f.read(), re.MULTILINE)
    answer = txt[: -len(".txt")] + ".csv"
    if not os.path.exists(answer):
        return None, ["no answer file"]
    with open(answer, newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS:
            return None, [f"header must be {','.join(FIELDS)}"]
        rows = list(reader)
    errors = []
    seen = collections.Counter(r["sha"] for r in rows)
    errors += [f"{s}: listed {n} times" for s, n in seen.items() if n > 1]
    errors += [f"{s}: not in this batch" for s in seen if s not in expected]
    errors += [f"{s}: missing" for s in expected if s not in seen]
    for r in rows:
        if r["kind"] not in KINDS:
            errors.append(f"{r['sha']}: unknown kind {r['kind']!r}")
        bad = [c for c in r["checks"].split(";") if c and not CHECK_NAME.fullmatch(c)]
        if bad:
            errors.append(f"{r['sha']}: bad check names {bad}")
        if r["sha"] in known:
            errors.append(f"{r['sha']}: already classified")
    return rows, errors


def merge(in_dir):
    kinds = read_kinds()
    added = rejected = 0
    for txt in sorted(glob.glob(os.path.join(in_dir, "batch-*.txt"))):
        rows, errors = check_batch(txt, kinds)
        name = os.path.basename(txt)
        if errors:
            rejected += 1
            print(f"{name}: rejected")
            for e in errors[:10]:
                print(f"  {e}")
            continue
        for r in rows:
            kinds[r["sha"]] = {k: r[k] for k in FIELDS}
        added += len(rows)
        print(f"{name}: {len(rows)} commits")
    order = {c["sha"]: i for i, c in enumerate(read_commits())}
    with open(KINDS_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(sorted(kinds.values(), key=lambda r: order.get(r["sha"], -1)))
    print(f"added {added} commits, {rejected} batches rejected")
    if rejected:
        sys.exit(1)


def monthly(since=2016):
    """Commits per month by kind; unclassified ones in their own column."""
    kinds = read_kinds()
    counts = collections.defaultdict(collections.Counter)
    for c in read_commits():
        if int(c["date"][:4]) >= since:
            kind = kinds[c["sha"]]["kind"] if c["sha"] in kinds else "unclassified"
            counts[c["date"][:7]][kind] += 1
    rows = []
    y, m = since, 1
    while (period := f"{y}-{m:02}") <= max(counts):
        row = {"period": period, "date": f"{period}-01"}
        for k in KINDS + ("unclassified",):
            row[k.replace("-", "_")] = counts[period][k]
        rows.append(row)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("todo")
    b = sub.add_parser("batches")
    b.add_argument("dir")
    b.add_argument("--size", type=int, default=100)
    sub.add_parser("check").add_argument("batch")
    sub.add_parser("merge").add_argument("dir")
    args = ap.parse_args()

    if args.cmd == "todo":
        todo = unclassified()
        years = collections.Counter(c["date"][:4] for c in todo)
        print(f"{len(todo)} unclassified commits: {dict(sorted(years.items()))}")
    elif args.cmd == "batches":
        batches(args.dir, args.size)
    elif args.cmd == "check":
        rows, errors = check_batch(args.batch, read_kinds())
        print("\n".join(errors) if errors else f"ok, {len(rows)} commits")
        sys.exit(1 if errors else 0)
    elif args.cmd == "merge":
        merge(args.dir)
    else:
        write_csv(os.path.join(GIT_DATA, "commit_kinds_monthly.csv"), monthly())


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
