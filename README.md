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
│   ├── cache/prs.jsonl.asof # UTC snapshot time for reproducible PR metrics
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

For the PR dashboard alone, no LLVM checkout is needed.

```bash
make update-prs     # fetch from GitHub with gh, then rebuild PR CSVs and dashboard JSON
make rebuild-prs    # repeat offline using the same snapshot
python3 -m unittest discover -s tests
```

Keep `data/cache/prs.jsonl` and `data/cache/prs.jsonl.asof` together.
The fetcher records the UTC collection time even on days with no changes.
Rebuilding uses this time for PR ages, open counts and incomplete months.
The offline rebuild also reads the committed `data/git/loc_monthly.csv`.
The daily Git collection refreshes that file from the pinned LLVM revision.
The initial snapshot uses the cache commit timestamp. For an older cache
without a timestamp, use `python3 -m collect.pr_metrics --prs PATH --as-of
2026-12-13T18:58:49Z` with its actual capture time. This sets the clock for
the supplied data and cannot reconstruct an earlier GitHub state.

Pull requests are fetched incrementally. `data/cache/prs.jsonl` keeps the raw
API response for every PR; each run searches PRs newest-updated first and stops
at the first one the cache already has in the same state, so a daily run asks
GitHub for a few dozen PRs instead of all of them. To rebuild the cache from
scratch, run `python3 -m collect.fetch_prs --full`, or start the workflow
manually with "Re-fetch all pull requests" checked.

| File | Content |
|---|---|
| `git/loc_yearly.csv` | Lines of C/C++ and Python code (sources, tests) and number of checks at each year end |
| `git/loc_monthly.csv` | clang-tidy source LOC and commit at each UTC month end since September 2023, up to the pinned revision |
| `git/yearly.csv`, `git/monthly.csv` | Commits, authors, new authors, review links, churn |
| `git/llvm_yearly.csv` | Authors and commits of the whole monorepo, for comparison |
| `git/commits.csv` | One row per commit touching clang-tidy code or tests |
| `git/commit_activity.csv` | Monthly commit counts per author since 2016 |
| `git/commit_kinds.csv` | What each commit does (new check, feature, false positive / false negative / other bug fix, refactoring / NFC, revert, other), classified by AI agents |
| `git/commit_kinds_monthly.csv` | Commits per month by kind |
| `prs/yearly.csv`, `prs/quarterly.csv`, `prs/monthly.csv` | PR flow, response and merge times, reviewers |
| `prs/community_monthly.csv` | Monthly reviewer counts, retention, PRs reviewed exclusively by the top three and merged PRs by approver count |
| `prs/reviewer_activity.csv` | Distinct PRs by month of review and GitHub login |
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

Each heatmap has its own controls directly above it on the dashboard.
Click a preset or enter a positive whole number and press Enter. Both
limits default to 15 and work independently. Scroll inside a heatmap to see
all selected people in one list. Month headers stay visible while scrolling.
Hover over a cell for the exact count. Use the dashboard time picker to
change the range. In single-panel view, return to the dashboard to change
the limit.

Docker Compose installs [Business Variable](https://grafana.com/grafana/plugins/volkovlabs-variable-panel/)
for the controls and [Business Text](https://grafana.com/grafana/plugins/marcusolsson-dynamictext-panel/)
for the scrollable heatmaps. Run `make dashboard` after editing
`grafana/heatmap.html` or `grafana/heatmap.css` to embed them in the dashboard.

### Community Health

Reviewer activity uses review submission dates in UTC, including reviews
of older PRs. The current month is partial. Bots, unknown logins and
self-reviews are excluded.

- **Review activity** ranks GitHub logins by the sum of their monthly PR
  counts in the selected time range, breaking ties by login. Each PR counts
  once per reviewer per month. Gray means zero reviews.
- **Reviewers by monthly PR count** groups all reviewers by the
  number of distinct PRs they reviewed that month (1–2, 3–9, 10–19, 20+).
- **Merged PRs by number of approvers** groups PRs by merge month and by
  distinct people with an `APPROVED` review submitted no later than the
  merge (0, 1, 2, 3+). A repeated approval by one person counts once.
  The cache reports current review states. Dismissed approvals and
  missing identities cannot be recovered from this snapshot.
- **Active reviewers** counts people who reviewed at least three distinct
  PRs that month.
- **Effective reviewers** uses all submitted reviews, with no activity threshold.
  A code review with only a comment counts, as do approvals, requests for
  changes and later dismissed reviews. General PR discussion is excluded.
  Each reviewer counts once per PR per month. Three people reviewing the same
  PR contribute three pairs. If `nᵢ` is each person's distinct PR count, the
  effective count is `(Σ nᵢ)² / Σ nᵢ²` (inverse Herfindahl–Hirschman index).
  Three equal shares give 3. More concentrated reviews give a smaller value.
- **LOC per effective reviewer** divides that month's clang-tidy source
  lines by the unrounded effective count. Tests, comments and blank lines
  are excluded. The current month uses the latest available snapshot.
  Both charts leave a gap when there are no reviews.
- **PRs reviewed only by the top 3 each month** shows the share of PRs reviewed only by the
  three busiest reviewers in the month. Reviewers are ranked by distinct
  PRs, with ties broken by login. The **review share** chart counts
  reviewer–PR pairs by the PR's opening month, including
  PRs that others also reviewed.
- **PRs open for over 90 days** excludes drafts and shows age since opening. The chart
  also tracks how many still lack a review. Age alone does not establish
  inactivity. Historical counts use the latest known draft status.

### Contributors and code

**Commit activity** ranks authors by total commits in the selected time range,
breaking ties by display name. The CSV includes all authors.
Each cell shows one author's count for a calendar month. Gray means zero.
Commit dates and bot filtering match the other Git charts.

The heatmap links each commit's PR number to the merged PR author's GitHub
login. Multiple Git names for the same login share a row. Without a linked
PR, a Git name inherits a login only if its linked commits all point to one
account. This is an inference and can conflate namesakes. Otherwise the
heatmap keeps the normalized Git name. The other charts keep their existing
Git author counts.

Each commit counts once if it touches any file under `clang-tools-extra/` in
`clang-tidy/`, `clang-tidy-vs/`, `test/clang-tidy/` or `unittests/clang-tidy/`.
This includes LLVM-wide changes touching those paths. Changes confined to
`docs/clang-tidy/` are excluded.

The daily update refreshes the heatmap after collecting PRs. To rebuild its
CSV offline from `data/git/commits.csv` and `data/prs/prs.csv`, run
`python3 -m collect.git_metrics --activity-only`.

### Running Grafana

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
4. If ports 80 and 443 are free, point a DNS record at the server, set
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

### Restoring shared HTTPS for metrics.clang-tidy.com

Deploy Spredy in `~/spredy` first, with its Caddy service listening on ports
80 and 443. Point the metrics domain at the same host. The server needs
Docker Compose with `!reset` support, Bash, rsync and OpenSSL. Run this
command from the repository root using the same SSH account as Spredy.

```bash
scripts/setup_https.sh user@host
```

This installs the files in `scripts/https/`, deploys Grafana and connects
the two Caddy services through the internal `metrics-ingress` network.
Spredy's Caddy terminates TLS for both domains. The first setup may briefly
interrupt both sites while Compose recreates that container. Grafana only
publishes `127.0.0.1:8080` on the host.

On a fresh install the script generates an admin password on the server in
`~/clang-tidy-metrics/grafana/.env`. On an existing install it backs up the
file before changing the keys listed in `scripts/https/settings.env` and
preserves the password and anonymous access setting. It stops if an existing
Caddy file or Compose override at a managed path differs from the template.

To compare the installed files and validate both configurations without
restarting services, run `scripts/setup_https.sh user@host --check`.
Continue deploying Grafana through GitHub Actions. The shared routing files
live outside the directories synced by `grafana/deploy.sh`. Keep
`~/spredy/compose.override.yaml` and `~/spredy/edge/` in place when deploying
Spredy. Use `docker compose` from its directory so the override is loaded.

## Development

```bash
make activate   # venv/ with the linters
make lint
make format
```
