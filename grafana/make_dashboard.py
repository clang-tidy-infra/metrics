#!/usr/bin/env python3
"""Generate dashboards/clang-tidy-metrics.json.

Every panel reads one CSV from data/ through the Infinity datasource (uid
metrics-csv), with paths relative to the datasource base URL. A series is
either a CSV column or an Infinity computed-column expression over CSV columns
(e.g. "pr_authors - new_pr_authors").
"""

import json
import os
import re

DS = {"type": "yesoreyeram-infinity-datasource", "uid": "metrics-csv"}
BLUE, ORANGE, AQUA, YELLOW = "#3987e5", "#d95926", "#199e70", "#c98500"
MAGENTA, GREEN, VIOLET = "#d55181", "#008300", "#9085e9"
# Commits by kind need an eighth hue. Red sits too close to orange (OKLab
# Delta E 7); this olive is at least 10 from every other series, as far as the
# palette's own closest pair (blue and violet).
OLIVE = "#86a030"
# Not a series of its own: commits not classified yet.
DARK_GRAY = "#4c5058"
FIRST_PR_YEAR = 2023
# The time series hold monthly or daily PR data from here on.
PR_DATA_START = "2023-09-01T00:00:00.000Z"
# The only ranges the time picker offers: with monthly points, anything
# shorter than a year shows a handful of points or bars.
QUICK_RANGES = [
    {"display": "All PR data (since Sep 2023)", "from": PR_DATA_START, "to": "now"},
    {"display": "Last 2 years", "from": "now-2y", "to": "now"},
    {"display": "Last 1 year", "from": "now-1y", "to": "now"},
    {"display": "Previous year", "from": "now-1y/y", "to": "now-1y/y"},
]
# Reviewer table columns are per year; years without data stay hidden.
REVIEW_YEARS = list(range(FIRST_PR_YEAR, 2031))
# One line per top-N review share; keep in sync with TOP_N in
# collect/pr_metrics.py. The lines are nested (top-1 <= top-2 <= ...), so they
# take an ordinal blue ramp, darkest for top-1, checked against Grafana's dark
# panel surface (#181b1f).
TOP_N = (1, 2, 3, 5, 10)
TOP_COLORS = ("#1757ac", "#257de0", "#519ced", "#84b9f3", "#cce3fd")
# Commit authors by commits (5+, 2-4, 1): ordered groups, same ramp in 3 steps,
# brightest for the regulars.
DEPTH_COLORS = ("#b6d5f8", "#519ced", "#1757ac")
# Percentile lines p50, p75, p90, p95: nested too, same ramp in 4 steps.
PCT_COLORS = ("#1757ac", "#338ced", "#84b9f3", "#cce3fd")
LOG_SCALE = (
    "Log scale: in a typical month p95 is 20-50 times p50 (up to 300), so a "
    "linear axis would flatten p50 to the floor."
)


def percentiles(column):
    """{csv column: (label, color)} for p50..p95 of a metric; p50 is stored as
    median_<metric> in the CSVs."""
    cols = [f"median_{column}"] + [f"p{p}_{column}" for p in (75, 90, 95)]
    labels = ["p50", "p75", "p90", "p95"]
    return {c: (n, color) for c, n, color in zip(cols, labels, PCT_COLORS)}


class Layout:
    """Places panels left to right on the 24-column grid."""

    def __init__(self):
        self.x = self.y = self.row_h = 0
        self.panels = []
        self.next_id = 1

    def add(self, panel, w, h):
        if self.x + w > 24:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        panel["id"] = self.next_id
        panel["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.next_id += 1
        self.x += w
        self.row_h = max(self.row_h, h)
        self.panels.append(panel)

    def row(self, title):
        self.x, self.y = 0, self.y + self.row_h
        self.row_h = 0
        self.add(
            {"type": "row", "title": title, "collapsed": False, "panels": []}, 24, 1
        )


def query(csv, columns, computed=(), ref="A"):
    """columns: (csv column, display name, type) with type in
    timestamp | number | string. computed: (expression, display name) pairs,
    Infinity computed columns over the display names of `columns`; the
    expressions may use dashboard variables."""
    q = {
        "refId": ref,
        "datasource": DS,
        "type": "csv",
        "source": "url",
        "parser": "backend",
        "format": "table",
        "url": csv,
        "url_options": {"method": "GET", "data": ""},
        "root_selector": "",
        "columns": [{"selector": s, "text": t, "type": ty} for s, t, ty in columns],
        "filters": [],
    }
    if computed:
        q["computed_columns"] = [
            {"selector": e, "text": n, "type": "number"} for e, n in computed
        ]
    return q


def is_column(selector):
    return re.fullmatch(r"\w+", selector) is not None


def series_query(csv, x, series, inputs=()):
    """x: (csv column, display name, type) or None. series: {csv column or
    expression: (display name, color)}. inputs: every CSV column the
    expressions use; they are read under their own names, since expressions
    see display names, and dropped by organize(). A series that is itself an
    input is passed through as a computed column."""
    direct = [c for c in series if is_column(c) and c not in inputs]
    cols = [x] if x else []
    cols += [(c, series[c][0], "number") for c in direct]
    cols += [(c, c, "number") for c in inputs]
    computed = [(c, n) for c, (n, _) in series.items() if c not in direct]
    return query(csv, cols, computed)


def organize(names, exclude=()):
    """Infinity's backend parser sorts columns by name; put them back and drop
    the inputs of computed columns."""
    return {
        "id": "organize",
        "options": {
            "indexByName": {n: i for i, n in enumerate(names)},
            "excludeByName": {n: True for n in exclude},
        },
    }


def series_overrides(series, unit):
    """Fixed color per series; the unit goes on series only, not on the x field."""
    return [
        {
            "matcher": {"id": "byName", "options": name},
            "properties": [
                {"id": "color", "value": {"mode": "fixed", "fixedColor": c}},
                {"id": "unit", "value": unit},
            ],
        }
        for name, c in series.values()
    ]


def color_overrides(colors):
    return [
        {
            "matcher": {"id": "byName", "options": name},
            "properties": [
                {"id": "color", "value": {"mode": "fixed", "fixedColor": c}}
            ],
        }
        for name, c in colors.items()
    ]


def legend():
    return {"displayMode": "list", "placement": "bottom", "showLegend": True}


def in_time_range():
    """Keeps the rows whose Time is inside the dashboard time range. Time
    series panels only clip the axis; stat panels reduce every row they get,
    so they need this to follow the time picker."""
    return {
        "id": "filterByValue",
        "options": {
            "type": "include",
            "match": "all",
            "filters": [
                {
                    "fieldName": "Time",
                    "config": {"id": op, "options": {"value": bound}},
                }
                for op, bound in [
                    ("greaterOrEqual", "${__from}"),
                    ("lowerOrEqual", "${__to}"),
                ]
            ],
        },
    }


def stat(title, csv, time_col, column, unit="none", description=""):
    """The last value in the time range, with a sparkline over the range."""
    return {
        "type": "stat",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": [
            query(csv, [(time_col, "Time", "timestamp"), (column, title, "number")])
        ],
        "transformations": [in_time_range()],
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "none",
            "graphMode": "area",
            "textMode": "value",
            "justifyMode": "center",
        },
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "decimals": 0,
                "color": {"mode": "fixed", "fixedColor": BLUE},
            },
            "overrides": [],
        },
    }


def year_stat(title, column, unit="none", description=""):
    """The value for the last year in the time range from prs/yearly.csv, with
    the year shown above it. The year comes from the row itself: putting
    ${__to:date:YYYY} in the title would format the date in the browser's
    time zone, so a range ending on 31 Dec UTC shows the next year east of
    UTC."""
    panel = stat(title, "prs/yearly.csv", "date", column, unit, description)
    # A string field in the row names the value in "all values" mode.
    panel["targets"][0]["columns"].insert(
        1, {"selector": "period", "text": "Year", "type": "string"}
    )
    panel["transformations"].append(
        {"id": "sortBy", "options": {"sort": [{"field": "Time", "desc": True}]}}
    )
    panel["options"].update(
        reduceOptions={
            "values": True,
            "limit": 1,
            "fields": f"/^{re.escape(title)}$/",
            "calcs": [],
        },
        graphMode="none",
        textMode="value_and_name",
    )
    # Otherwise a percent unit turns the year 2025 into 202500%.
    panel["fieldConfig"]["overrides"].append(
        {
            "matcher": {"id": "byName", "options": "Year"},
            "properties": [{"id": "unit", "value": "string"}],
        }
    )
    return panel


def timeseries(
    title,
    csv,
    time_col,
    series,
    unit="none",
    bars=False,
    log=False,
    stack=False,
    lines=(),
    inputs=(),
    fill=8,
    **extra,
):
    """series: {csv column or expression: (display name, color)}. With bars,
    the series named in `lines` are still drawn as unstacked lines."""
    custom = {
        "drawStyle": "bars" if bars else "line",
        # Rows are dated on the 1st of the month: draw each bar over its
        # month, not centered on its first day, so a range ending on 31 Dec
        # shows no half bar of January.
        "barAlignment": 1,
        "lineWidth": 2,
        "fillOpacity": 60 if bars else fill,
        "pointSize": 4,
        "showPoints": "never",
        "spanNulls": True,
        "axisSoftMin": 0,
        "stacking": {"mode": "normal" if stack else "none", "group": "A"},
        "scaleDistribution": {"type": "log", "log": 10} if log else {"type": "linear"},
    }
    if log:
        # Say so on the axis itself: equal steps are x10, not +N.
        custom["axisLabel"] = "log scale"
    as_line = [
        {
            "matcher": {"id": "byName", "options": name},
            "properties": [
                {"id": "custom.drawStyle", "value": "line"},
                {"id": "custom.fillOpacity", "value": 0},
                {"id": "custom.showPoints", "value": "always"},
                {"id": "custom.stacking", "value": {"mode": "none", "group": "A"}},
            ],
        }
        for name in lines
    ]
    return {
        "type": "timeseries",
        "title": title,
        "datasource": DS,
        "targets": [series_query(csv, (time_col, "Time", "timestamp"), series, inputs)],
        "transformations": [
            organize(["Time"] + [n for n, _ in series.values()], inputs)
        ]
        # The next month's bar starts on the range end and would show a sliver.
        + ([in_time_range()] if bars else []),
        "options": {
            "legend": legend(),
            "tooltip": {"mode": "multi", "sort": "none"},
        },
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "custom": custom,
                "color": {"mode": "palette-classic"},
            },
            "overrides": color_overrides({n: c for n, c in series.values()}) + as_line,
        },
        **extra,
    }


def barchart(title, csv, x_col, series, unit="none", stack=False, inputs=(), **extra):
    """Bars over a categorical x (year, month), grouped or stacked."""
    return {
        "type": "barchart",
        "title": title,
        "datasource": DS,
        "targets": [series_query(csv, (x_col, "Period", "string"), series, inputs)],
        "transformations": [
            organize(["Period"] + [n for n, _ in series.values()], inputs)
        ],
        "options": {
            "xField": "Period",
            "orientation": "vertical",
            "stacking": "normal" if stack else "none",
            "groupWidth": 0.75,
            "barWidth": 0.9,
            "showValue": "never",
            "xTickLabelSpacing": 60,
            "legend": legend(),
            "tooltip": {"mode": "multi", "sort": "none"},
        },
        "fieldConfig": {
            "defaults": {"custom": {"fillOpacity": 85, "lineWidth": 0}},
            "overrides": series_overrides(series, unit),
        },
        **extra,
    }


def reviewers_table():
    cols = [("reviewer", "Reviewer", "string"), ("total_reviewed", "Total", "number")]
    cols += [(f"{y}_reviewed", str(y), "number") for y in REVIEW_YEARS]
    heat = {"type": "color-background", "mode": "gradient"}
    blues = {
        "mode": "absolute",
        "steps": [
            {"color": "transparent", "value": None},
            {"color": "#184f95", "value": 20},
            {"color": "#256abf", "value": 100},
            {"color": "#3987e5", "value": 200},
        ],
    }
    return {
        "type": "table",
        "title": "Reviewers: PRs reviewed per year",
        "description": "A PR counts for a reviewer if they submitted at least one "
        "review on it (approve, request changes or review comment). "
        "The author and bots are excluded. PRs are counted in the year they "
        "were opened.",
        "datasource": DS,
        "targets": [query("prs/reviewers.csv", cols)],
        "transformations": [
            {"id": "sortBy", "options": {"sort": [{"field": "Total", "desc": True}]}},
            {"id": "limit", "options": {"limitField": 25}},
            organize([t for _, t, _ in cols]),
        ],
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
        "fieldConfig": {
            "defaults": {
                "custom": {"align": "auto", "cellOptions": heat},
                "thresholds": blues,
                "color": {"mode": "thresholds"},
                "noValue": "",
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "Reviewer"},
                    "properties": [
                        {"id": "custom.cellOptions", "value": {"type": "auto"}}
                    ],
                },
            ],
        },
    }


RESPONSE = (
    "A response is the first review or comment by anyone other than the PR "
    "author, bots excluded; it does not have to come from a reviewer with "
    "commit access."
)
REGULAR_REVIEWERS = "Reviewers (3+ PRs reviewed per month)"
SNAPSHOT = "At the end of each year; the current year shows today's value."
# Matches SRC_PATHS and TEST_PATHS in collect/git_metrics.py.
CLANG_TIDY_PATHS = (
    "Sources: clang-tools-extra/clang-tidy (checks, core, tools). Tests: "
    "clang-tools-extra/test/clang-tidy and unittests/clang-tidy."
)


def dashboard():
    L = Layout()
    L.row("Review queue")
    for title, col, desc in [
        ("Open PRs", "open", "Including drafts."),
        ("Open longer than 30 days", "open_older_30d", ""),
        ("Open, never reviewed", "open_no_review", ""),
    ]:
        desc = f"At the end of the time range. {desc}".strip()
        L.add(stat(title, "prs/backlog_daily.csv", "at", col, description=desc), 4, 4)
    for title, col, unit, desc in [
        ("PRs opened", "opened", "none", ""),
        (
            "Active reviewers",
            "core_reviewers",
            "none",
            "People who reviewed at least 20 PRs opened that year.",
        ),
        (
            "Top-3 review share",
            "top3_review_share",
            "percentunit",
            (
                "Share of all (PR, reviewer) pairs that year taken by the three "
                "busiest reviewers. Other N: see the review-share panel below."
            ),
        ),
    ]:
        desc = (
            "For the last calendar year in the time range, so far if it is "
            f"the current one. {desc}"
        )
        L.add(year_stat(title, col, unit, desc.strip()), 4, 4)
    L.add(
        timeseries(
            "Open PRs at the end of each day",
            "prs/backlog_daily.csv",
            "at",
            {
                "open": ("Open", BLUE),
                "open_older_30d": ("Open > 30 days", ORANGE),
                "open_no_review": ("Never reviewed", AQUA),
            },
        ),
        24,
        9,
    )
    L.add(
        timeseries(
            "PRs opened each month: merged, closed or still open now",
            "prs/monthly.csv",
            "date",
            {
                "merged": ("Merged", BLUE),
                "closed_unmerged": ("Closed without merge", ORANGE),
                "still_open": ("Still open", YELLOW),
            },
            bars=True,
            stack=True,
            description="The bar height is how many PRs were opened that month. "
            "The colors split those same PRs by what happened to them as of "
            "today, whenever it happened. Recent months still have many open "
            "PRs, so their merged part keeps growing.",
        ),
        24,
        9,
    )
    L.add(
        timeseries(
            "Time to first response",
            "prs/monthly.csv",
            "date",
            percentiles("first_response_h"),
            unit="h",
            log=True,
            fill=0,
            description=f"For PRs opened that month. {RESPONSE} {LOG_SCALE}",
        ),
        8,
        8,
    )
    L.add(
        timeseries(
            "Time from open to merge",
            "prs/monthly.csv",
            "date",
            percentiles("days_to_merge"),
            unit="d",
            log=True,
            fill=0,
            description=f"For merged PRs opened that month. {LOG_SCALE}",
        ),
        8,
        8,
    )
    L.add(
        timeseries(
            "PRs without a response in their first week",
            "prs/monthly.csv",
            "date",
            {"pct_no_response_7d": ("% of PRs opened that month", BLUE)},
            unit="percent",
            bars=True,
            description=f"{RESPONSE} A PR counts once it is 7 days old, so the "
            "current month covers only its first days. A month has 30-100 PRs, "
            "so one PR moves the bar by 1-3 points.",
        ),
        8,
        8,
    )

    L.row("People")
    L.add(
        timeseries(
            "PR authors and reviewers per month",
            "prs/monthly.csv",
            "date",
            {
                "pr_authors - new_pr_authors": ("Repeat PR authors", BLUE),
                "new_pr_authors": ("First PR authors", ORANGE),
                "regular_reviewers": (REGULAR_REVIEWERS, AQUA),
            },
            bars=True,
            stack=True,
            lines=[REGULAR_REVIEWERS],
            inputs=["pr_authors", "new_pr_authors"],
            description="Bars: people who opened a clang-tidy PR that month, "
            "split by whether it was their first one. PR data starts in "
            "September 2023, so the first months count everyone as new. "
            "Line: people other than the author who reviewed at least 3 PRs "
            "opened that month (approve, request changes or review comment); "
            "one-off reviews are left out.",
        ),
        12,
        8,
    )
    top_share = timeseries(
        "Top reviewers' share of reviews per month",
        "prs/monthly.csv",
        "date",
        # In percent rather than percentunit: whole-number decimals then work
        # for both the axis and the tooltip.
        {
            f"top{n}_review_share * 100": (f"Top-{n}", color)
            for n, color in zip(TOP_N, TOP_COLORS)
        },
        unit="percent",
        fill=0,
        inputs=[f"top{n}_review_share" for n in TOP_N],
        description="Share of all (PR, reviewer) pairs for PRs opened that "
        "month taken by the N busiest reviewers of the month, one line per "
        "N. Click a legend entry to show only that line, Ctrl/Cmd+click to "
        "add or remove lines.",
    )
    # Tooltip rows in the same top-to-bottom order as the lines.
    top_share["options"]["tooltip"]["sort"] = "desc"
    top_share["fieldConfig"]["defaults"].update(decimals=0, max=100)
    L.add(top_share, 12, 8)
    # Last in the section, below the charts.
    L.add(reviewers_table(), 24, 12)

    # Yearly git history from 2016 on: these charts ignore the time range, which
    # would otherwise cut them to the PR era.
    L.row("Contributors and code: all years since 2016, whatever the time range")
    L.add(
        barchart(
            "clang-tidy commit authors per year",
            "git/yearly.csv",
            "period",
            {
                "authors - new_authors": ("Repeat commit authors", BLUE),
                "new_authors": ("First commit authors", ORANGE),
            },
            stack=True,
            inputs=["authors", "new_authors"],
            description="People with at least one commit to clang-tidy code or "
            "tests that year, bots excluded. First commit authors: their first "
            "clang-tidy commit was that year. In the SVN era the author is taken from "
            "'Patch by' lines when present.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "clang-tidy commit authors by number of commits",
            "git/yearly.csv",
            "period",
            # Ordered groups: one blue ramp, the regulars brightest.
            {
                "authors_ge5_commits": ("5+ commits", DEPTH_COLORS[0]),
                "authors - one_commit_authors - authors_ge5_commits": (
                    "2-4 commits",
                    DEPTH_COLORS[1],
                ),
                "one_commit_authors": ("1 commit", DEPTH_COLORS[2]),
            },
            stack=True,
            inputs=["authors", "one_commit_authors", "authors_ge5_commits"],
            description="The same people as the chart on the left, split by "
            "how many commits to clang-tidy code or tests they made that year.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Commits to clang-tidy code and tests per year",
            "git/yearly.csv",
            "period",
            {
                "commits - via_github_pr - no_review_link": (
                    "Reviewed on Phabricator",
                    BLUE,
                ),
                "via_github_pr": ("GitHub PR", ORANGE),
                "no_review_link": ("No review link", AQUA),
            },
            stack=True,
            inputs=["commits", "via_github_pr", "no_review_link"],
            description="The bar height is all commits that year. A few commits "
            "link both a Phabricator review and a GitHub PR; they count as "
            "GitHub PR.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "clang-tidy checks",
            "git/loc_yearly.csv",
            "year",
            {"checks": ("Checks", BLUE)},
            description=f"Registered checks, including aliases. {SNAPSHOT}",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "clang-tidy lines of code",
            "git/loc_yearly.csv",
            "year",
            {"src_code": ("Source LOC", BLUE), "test_code": ("Test LOC", ORANGE)},
            unit="short",
            stack=True,
            description="All of clang-tidy: the bar height is sources plus "
            f"tests. {CLANG_TIDY_PATHS} C/C++ and Python code lines, without "
            f"blanks and comments. {SNAPSHOT}",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "clang-tidy lines of code: net change per month",
            "git/monthly.csv",
            "period",
            {
                "src_added - src_deleted": ("Source LOC", BLUE),
                "test_added - test_deleted": ("Test LOC", ORANGE),
            },
            unit="short",
            stack=True,
            inputs=["src_added", "src_deleted", "test_added", "test_deleted"],
            description=f"{CLANG_TIDY_PATHS} Lines added minus lines deleted in "
            "C/C++ and Python files that month, from git diffs. Unlike the "
            "yearly chart this also counts blank and comment lines.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "clang-tidy commits per month by kind",
            "git/commit_kinds_monthly.csv",
            "period",
            # Keep in sync with KINDS in collect/commit_kinds.py.
            {
                "new_check": ("New check", BLUE),
                "feature": ("Feature", ORANGE),
                "fp": ("False positive fix", AQUA),
                "fn": ("False negative fix", YELLOW),
                "bug": ("Other bug fix", MAGENTA),
                "revert": ("Revert", GREEN),
                "other": ("Other", VIOLET),
                "nfc": ("Refactoring / NFC", OLIVE),
                "unclassified": ("Not classified yet", DARK_GRAY),
            },
            stack=True,
            description="The same commits as the commit charts above, each "
            "classified by an AI agent from its message, files and release "
            "note. Feature: new functionality in a check or in clang-tidy "
            "itself. False positive fix: a check stops warning on correct "
            "code; false negative fix: it starts catching code it missed. "
            "Other bug fix: crashes, broken fix-its, wrong messages, tool "
            "bugs. Refactoring / NFC: nothing users see, including docs, "
            "tests, build fixes and LLVM-wide changes that touch clang-tidy. "
            "Revert: any revert; a reland counts as the change it brings "
            "back. Other: renamed or removed checks and the rare commit that "
            "fits nothing else. New commits stay unclassified until the "
            "next agent run. The definitions are in prompts/classify-batch.md.",
        ),
        24,
        9,
    )

    return {
        "uid": "clang-tidy-metrics",
        "title": "clang-tidy metrics",
        "description": "Review load, contributors and code size of clang-tidy in llvm/llvm-project.",
        "tags": ["clang-tidy", "llvm"],
        "timezone": "utc",
        "editable": False,
        "graphTooltip": 1,
        "schemaVersion": 41,
        "refresh": "",
        "time": {"from": PR_DATA_START, "to": "now"},
        "timepicker": {"quick_ranges": QUICK_RANGES},
        "templating": {"list": []},
        "annotations": {"list": []},
        "links": [
            {
                "title": "Data and scripts",
                "type": "link",
                "url": "https://github.com/clang-tidy-infra/metrics",
                "targetBlank": True,
            }
        ],
        "panels": L.panels,
    }


def main():
    out = os.path.join(
        os.path.dirname(__file__), "dashboards", "clang-tidy-metrics.json"
    )
    with open(out, "w") as f:
        json.dump(dashboard(), f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
