# clang-tidy metrics

Metrics for clang-tidy development in
[llvm/llvm-project](https://github.com/llvm/llvm-project): code size, commits,
contributors and pull request review load, from 2016 to today. A GitHub
workflow refreshes the data every day; a Grafana dashboard shows it.

## Layout

```text
.
├── collect/                 # Data collection (python3 -m collect.<module>)
│   ├── common.py            #   Paths and CSV helper
│   ├── git_metrics.py       #   LOC, commits, authors from llvm-project history
│   ├── fetch_prs.py         #   clang-tidy PRs from the GitHub GraphQL API (incremental)
│   └── pr_metrics.py        #   Review load from the fetched PRs
├── data/
│   ├── cache/prs.jsonl      # Raw PRs from the GitHub API, one per line (committed)
│   ├── git/                 # From git history (committed daily)
│   ├── prs/                 # From GitHub PRs (committed daily)
│   └── raw/                 # Intermediate files (not committed)
├── grafana/                 # Docker Compose, provisioning, dashboard
├── report/                  # Standalone HTML report (python3 -m report.build)
├── scripts/
│   ├── setup_llvm.sh        # Prepare the llvm-project submodule
│   └── update.sh            # Run the whole pipeline
├── llvm-project/            # Submodule (see below)
└── .github/workflows/update-metrics.yaml
```

## The llvm-project submodule

The metrics need the whole history of llvm-project, but file contents only for
the clang-tidy directories. A regular `git submodule update --init` would check
out the entire monorepo, so do not clone this repository with `--recursive`.
Instead run:

```bash
scripts/setup_llvm.sh            # check out the pinned revision (~1 GB, a few minutes)
scripts/setup_llvm.sh --latest   # move to the latest llvm-project main
```

It makes a blobless clone with a sparse checkout and downloads file contents
for clang-tidy paths with `git backfill`, which needs git 2.49 or newer.

## Collecting the data

```bash
gh auth login              # collect.fetch_prs uses the GitHub API through gh
make update                # or: make update-latest
```

The daily workflow does `make update-latest` and commits the submodule and
`data/` together.

Pull requests are fetched incrementally. `data/cache/prs.jsonl` keeps the raw
API response for every PR; each run searches PRs newest-updated first and stops
at the first one the cache already has in the same state, so a daily run asks
GitHub for a few dozen PRs instead of all of them. To rebuild the cache from
scratch, run `python3 -m collect.fetch_prs --full`, or start the workflow
manually with "Re-fetch all pull requests" checked.

| File | Content |
|---|---|
| `git/loc_yearly.csv` | Lines of C/C++ and Python code (sources, tests) and number of checks at each year end |
| `git/yearly.csv`, `git/monthly.csv` | Commits, authors, new authors, review links, churn |
| `git/llvm_yearly.csv` | Authors and commits of the whole monorepo, for comparison |
| `git/commits.csv` | One row per commit touching clang-tidy code or tests |
| `git/commit_kinds.csv` | What each commit does (new check, feature, false positive / false negative / other bug fix, refactoring / NFC, revert, other), classified by AI agents |
| `git/commit_kinds_monthly.csv` | Commits per month by kind |
| `prs/yearly.csv`, `prs/quarterly.csv`, `prs/monthly.csv` | PR flow, response and merge times, reviewers |
| `prs/backlog_monthly.csv`, `prs/backlog_daily.csv` | Open PRs at the end of each month or day |
| `prs/prs.csv` | One row per PR |
| `prs/reviewers.csv` | PRs reviewed per person per year |

Commit kinds come from AI agents, since a commit message alone does not say
whether a fix removes a false positive or a false negative. Any coding agent
can do it: point it at `prompts/classify-commits.md`, which has it split the
commits that `git/commit_kinds.csv` does not cover yet into batches, give each
batch to a worker agent with `prompts/classify-batch.md` (the definitions of
the kinds), check and merge the answers, and commit them. The daily update
only counts; new commits show as unclassified until the next run.

Definitions and caveats (what counts as a reviewer, how authors are matched in
the SVN era, and so on) are in the module docstrings and at the bottom of the
HTML report (`make report`, then open `report/report.html`).

## Grafana

The dashboard reads `data/git/*.csv` and `data/prs/*.csv` with the
[Infinity](https://grafana.com/grafana/plugins/yesoreyeram-infinity-datasource/)
datasource. No database is needed: `data/` is mounted into the Grafana
container, which serves the files to itself.

Locally, against your `data/` (http://localhost:3000, admin/admin):

```bash
make grafana-local    # add DOCKER_COMPOSE=docker-compose if `docker compose` is missing
make grafana-down
```

On a server:

1. Install Docker Engine: https://docs.docker.com/engine/install/ubuntu/
2. `cp grafana/.env.example grafana/.env` and set `GRAFANA_ADMIN_PASSWORD`.
3. `make deploy HOST=user@host` (or `grafana/deploy.sh user@host`). Grafana
   then listens on `127.0.0.1:3000` of the server; open it with
   `ssh -L 3000:localhost:3000 user@host`.
4. For a public URL with HTTPS, point a DNS record at the server, set
   `GRAFANA_DOMAIN` and `GRAFANA_ROOT_URL` in `.env`, open ports 80 and 443, and
   run `grafana/deploy.sh user@host --https`.

A deploy copies `grafana/` and the CSVs to `~/clang-tidy-metrics` on the
server, laid out as in this repository, and the dashboard shows the copied data
right away. The first deploy uploads `grafana/.env`; later deploys never
overwrite the server's copy, so change settings in
`~/clang-tidy-metrics/grafana/.env` on the server.

`.github/workflows/deploy-grafana.yaml` deploys on every push to `main` that
changes `grafana/` or the data, and after each daily metrics update. It needs
the repository secrets `DEPLOY_HOST` (`user@host`), `DEPLOY_KNOWN_HOSTS` (the
server's line from `~/.ssh/known_hosts`) and `DEPLOY_SSH_KEY` (a private key
used only for deploys, whose public key is in the server's
`~/.ssh/authorized_keys`).

Anonymous visitors can view the dashboard (`GRAFANA_ANONYMOUS=true`). Set it to
`false` to require a login.

To change the dashboard, edit `grafana/make_dashboard.py` and run
`make dashboard`; the JSON in `grafana/dashboards/` is generated.

## Development

```bash
make activate   # venv/ with the linters
make lint
make format
```
