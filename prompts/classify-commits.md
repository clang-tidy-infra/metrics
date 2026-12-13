# Classify the new clang-tidy commits

This is the prompt for the coordinating agent. It works with any coding agent
that can run shell commands in this repository: give it this file, for
example "Follow prompts/classify-commits.md". It finds the commits that are
not classified yet, has worker agents classify them with
`prompts/classify-batch.md`, checks and merges their answers, and commits the
result. Use it for the first run over all history and for the regular runs
that pick up new commits.

`data/git/commits.csv` lists every commit to clang-tidy code or tests and is
rewritten by `collect.git_metrics` on every metrics update.
`data/git/commit_kinds.csv` holds the kind of each of them and is written
only by `python3 -m collect.commit_kinds merge`. The kinds are defined in
`prompts/classify-batch.md`, and also listed in `KINDS` in
`collect/commit_kinds.py` and in the dashboard panel in
`grafana/make_dashboard.py`; a change to the kinds touches all three.

Work from the repository root. You need git >= 2.49, python3 and network
access to GitHub for the llvm-project clone.

## 1. Prepare

```bash
git pull --ff-only
scripts/setup_llvm.sh          # llvm-project at the pinned revision, with the docs
python3 -m collect.commit_kinds todo
```

`commits.csv` must already list the new commits, which the daily Update
Metrics workflow takes care of. If `todo` reports 0, stop: there is nothing
to do.

## 2. Write the batches

```bash
RUN=data/raw/commit-kinds/$(date +%Y%m%d-%H%M%S)
python3 -m collect.commit_kinds batches "$RUN"
```

`data/raw/` is not committed. Each `batch-NNN.txt` holds up to 100 commits
with their message, changed files and release notes.

## 3. Classify

Give each batch file to its own worker agent. The worker's prompt is the full
text of `prompts/classify-batch.md` followed by a line with the batch path,
for example

    Your batch: data/raw/commit-kinds/20261213-120000/batch-007.txt

Use whatever your tool offers for this: sub-agents, parallel sessions, or
separate runs of the same agent. Run several at once if you can, but keep the
number modest (around 8) so the machine and the API limits cope. A mid-size
model is enough for the workers. If your tool cannot start other agents,
classify the batches yourself one at a time, each with a fresh reading of
`prompts/classify-batch.md`.

Each worker writes `batch-NNN.csv` next to its batch file. Do not edit the
workers' answers yourself.

## 4. Merge

```bash
python3 -m collect.commit_kinds merge "$RUN"
```

It checks every answer (every sha of the batch exactly once, known kinds,
plausible check names) and adds only the batches that pass. For a rejected
batch, delete its `.csv` and give the batch to a new worker together with the
errors `merge` printed, then run `merge` again; the batches already added are
reported as "already classified" and skipped. Give up on a batch after two
retries and name it in the final report.

## 5. Check a sample

Before committing, compare about 15 merged rows with their entries in the
batch files: a few of each of `fp`, `fn`, `bug`, `new-check` and `other`, and
a few from before 2019. `other` should be rare, a few commits per hundred. If
a whole batch is clearly wrong (for example a large part of it is `other`),
remove its rows from `data/git/commit_kinds.csv` and have it classified
again.

## 6. Rebuild the counts and commit

```bash
python3 -m collect.commit_kinds
git add data/git/commit_kinds.csv data/git/commit_kinds_monthly.csv
git commit -m "chore: classify <N> clang-tidy commits"
git push
```

Commit straight to `main`. The push starts the Deploy Grafana workflow, which
copies the new counts to the dashboard. Leave `data/raw/commit-kinds/` alone,
it is ignored by git.

## Report

Say how many commits were classified and how many of each kind, which batches
were retried or given up on, and anything in the sample check that looked
wrong.
