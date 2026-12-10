#!/usr/bin/env python3
"""Generate dashboards/clang-tidy-metrics.json.

Every panel reads one CSV from data/ through the Infinity datasource (uid
metrics-csv), with paths relative to the datasource base URL.
"""

import json
import os

DS = {"type": "yesoreyeram-infinity-datasource", "uid": "metrics-csv"}
BLUE, ORANGE, AQUA, YELLOW = "#3987e5", "#d95926", "#199e70", "#c98500"
FIRST_PR_YEAR = 2023
# Reviewer table columns are per year; years without data stay hidden.
REVIEW_YEARS = list(range(FIRST_PR_YEAR, 2031))

MILESTONES = """time,text
2019-10-21,SVN to git: llvm-project monorepo moves to GitHub
2022-01-01,Bugzilla to GitHub Issues
2023-09-01,Phabricator to GitHub pull requests
2026-01-16,LLVM AI tool policy (Assisted-by trailers)
"""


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


def query(csv, columns, ref="A"):
    """columns: (csv column, display name, type) with type in
    timestamp | number | string."""
    return {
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


def organize(names):
    """Infinity's backend parser sorts columns by name; put them back."""
    return {
        "id": "organize",
        "options": {"indexByName": {n: i for i, n in enumerate(names)}},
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


def stat(title, csv, column, name, unit="none", description=""):
    return {
        "type": "stat",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": [query(csv, [(column, name, "number")])],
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


def timeseries(
    title, csv, time_col, series, unit="none", bars=False, log=False, **extra
):
    """series: {csv column: (display name, color)}."""
    cols = [(time_col, "Time", "timestamp")]
    cols += [(c, n, "number") for c, (n, _) in series.items()]
    custom = {
        "drawStyle": "bars" if bars else "line",
        "lineWidth": 2,
        "fillOpacity": 60 if bars else 8,
        "pointSize": 4,
        "showPoints": "never",
        "spanNulls": True,
        "axisSoftMin": 0,
        "scaleDistribution": {"type": "log", "log": 10} if log else {"type": "linear"},
    }
    return {
        "type": "timeseries",
        "title": title,
        "datasource": DS,
        "targets": [query(csv, cols)],
        "transformations": [organize(["Time"] + [n for n, _ in series.values()])],
        "options": {
            "legend": {
                "displayMode": "list",
                "placement": "bottom",
                "showLegend": True,
            },
            "tooltip": {"mode": "multi", "sort": "none"},
        },
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "custom": custom,
                "color": {"mode": "palette-classic"},
            },
            "overrides": color_overrides({n: c for n, c in series.values()}),
        },
        **extra,
    }


def barchart(title, csv, x_col, series, unit="none", **extra):
    """Grouped bars over a categorical x (year, month)."""
    cols = [(x_col, "Period", "string")]
    cols += [(c, n, "number") for c, (n, _) in series.items()]
    return {
        "type": "barchart",
        "title": title,
        "datasource": DS,
        "targets": [query(csv, cols)],
        "transformations": [organize(["Period"] + [n for n, _ in series.values()])],
        "options": {
            "xField": "Period",
            "orientation": "vertical",
            "groupWidth": 0.75,
            "barWidth": 0.9,
            "showValue": "never",
            "xTickLabelSpacing": 60,
            "legend": {
                "displayMode": "list",
                "placement": "bottom",
                "showLegend": True,
            },
            "tooltip": {"mode": "multi", "sort": "none"},
        },
        "fieldConfig": {
            "defaults": {"custom": {"fillOpacity": 85, "lineWidth": 0}},
            "overrides": series_overrides(series, unit),
        },
        **extra,
    }


def hide(*names):
    return [
        {
            "matcher": {"id": "byName", "options": n},
            "properties": [{"id": "custom.hidden", "value": True}],
        }
        for n in names
    ]


def open_prs_table():
    cols = [
        ("number", "PR", "number"),
        ("title", "Title", "string"),
        ("url", "url", "string"),
        ("author", "Author", "string"),
        ("age_days", "Age, days", "number"),
        ("first_review", "First review", "timestamp"),
        ("reviewers", "Reviewers", "string"),
        ("additions", "+", "number"),
        ("deletions", "-", "number"),
        ("state", "state", "string"),
        ("draft", "draft", "number"),
    ]
    link = [
        {"title": "Open on GitHub", "url": "${__data.fields.url}", "targetBlank": True}
    ]
    age_thresholds = {
        "mode": "absolute",
        "steps": [
            {"color": "transparent", "value": None},
            {"color": "#c98500", "value": 30},
            {"color": "#d03b3b", "value": 90},
        ],
    }
    return {
        "type": "table",
        "title": "Open pull requests, oldest first",
        "description": "Non-draft open PRs. An empty 'First review' means nobody but "
        "the author and bots has reviewed it yet.",
        "datasource": DS,
        "targets": [query("prs/prs.csv", cols)],
        "transformations": [
            {
                "id": "filterByValue",
                "options": {
                    "type": "include",
                    "match": "all",
                    "filters": [
                        {
                            "fieldName": "state",
                            "config": {"id": "equal", "options": {"value": "OPEN"}},
                        },
                        {
                            "fieldName": "draft",
                            "config": {"id": "equal", "options": {"value": 0}},
                        },
                    ],
                },
            },
            {
                "id": "sortBy",
                "options": {"sort": [{"field": "Age, days", "desc": True}]},
            },
            organize([t for _, t, _ in cols]),
        ],
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
        "fieldConfig": {
            "defaults": {"custom": {"align": "auto", "filterable": True}},
            "overrides": hide("url", "state", "draft")
            + [
                {
                    "matcher": {"id": "byName", "options": "Title"},
                    "properties": [
                        {"id": "links", "value": link},
                        {"id": "custom.width", "value": 520},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "PR"},
                    "properties": [
                        {"id": "links", "value": link},
                        {"id": "custom.width", "value": 80},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "First review"},
                    "properties": [{"id": "unit", "value": "time:YYYY-MM-DD"}],
                },
                {
                    "matcher": {"id": "byName", "options": "Age, days"},
                    "properties": [
                        {"id": "decimals", "value": 0},
                        {"id": "thresholds", "value": age_thresholds},
                        {
                            "id": "custom.cellOptions",
                            "value": {"type": "color-background", "mode": "basic"},
                        },
                    ],
                },
            ],
        },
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
        "title": "Reviewers: PRs reviewed per year (PR creation year)",
        "description": "A PR counts for a reviewer if they submitted at least one "
        "review on it (approve, request changes or review comment). "
        "The author and bots are excluded.",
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


def dashboard():
    L = Layout()
    L.row("Review queue")
    for title, csv, col, unit, desc in [
        ("Open PRs", "prs/backlog_daily.csv", "open", "none", "Including drafts."),
        (
            "Open longer than 30 days",
            "prs/backlog_daily.csv",
            "open_older_30d",
            "none",
            "",
        ),
        ("Open, never reviewed", "prs/backlog_daily.csv", "open_no_review", "none", ""),
        ("PRs opened this year", "prs/yearly.csv", "opened", "none", ""),
        (
            "Active reviewers",
            "prs/yearly.csv",
            "core_reviewers",
            "none",
            "Reviewed at least 20 PRs opened this year.",
        ),
        (
            "Top-3 review share",
            "prs/yearly.csv",
            "top3_review_share",
            "percentunit",
            "Share of all (PR, reviewer) pairs this year taken by the three busiest reviewers.",
        ),
    ]:
        L.add(stat(title, csv, col, title, unit, desc), 4, 4)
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
        barchart(
            "PRs per month by creation date",
            "prs/monthly.csv",
            "period",
            {
                "opened": ("Opened", BLUE),
                "merged": ("Merged (so far)", ORANGE),
                "closed_unmerged": ("Closed without merge", AQUA),
            },
        ),
        24,
        9,
    )
    L.add(
        timeseries(
            "Hours to first human response",
            "prs/monthly.csv",
            "date",
            {
                "median_first_response_h": ("Median", BLUE),
                "p75_first_response_h": ("p75", ORANGE),
            },
            unit="h",
            log=True,
        ),
        8,
        8,
    )
    L.add(
        timeseries(
            "Days from open to merge",
            "prs/monthly.csv",
            "date",
            {
                "median_days_to_merge": ("Median", BLUE),
                "p75_days_to_merge": ("p75", ORANGE),
                "p90_days_to_merge": ("p90", AQUA),
            },
            unit="d",
            log=True,
        ),
        8,
        8,
    )
    L.add(
        timeseries(
            "PRs with no response for a week",
            "prs/monthly.csv",
            "date",
            {"pct_no_response_7d": ("% of PRs opened that month", BLUE)},
            unit="percent",
        ),
        8,
        8,
    )
    L.add(open_prs_table(), 24, 14)

    L.row("People")
    L.add(
        timeseries(
            "People per month",
            "prs/monthly.csv",
            "date",
            {
                "pr_authors": ("PR authors", BLUE),
                "pr_authors_merged": ("Authors with a merged PR", ORANGE),
                "reviewers": ("Reviewers", AQUA),
            },
        ),
        12,
        8,
    )
    L.add(
        timeseries(
            "Top-3 reviewers' share of reviews per month",
            "prs/monthly.csv",
            "date",
            {"top3_review_share": ("Top-3 share", BLUE)},
            unit="percentunit",
        ),
        12,
        8,
    )
    L.add(reviewers_table(), 24, 12)

    L.row("Contributors and code (since 2016)")
    L.add(
        barchart(
            "clang-tidy commit authors per year",
            "git/yearly.csv",
            "period",
            {
                "authors": ("Authors", BLUE),
                "new_authors": ("First clang-tidy commit", ORANGE),
            },
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "LLVM commit authors per year (whole monorepo)",
            "git/llvm_yearly.csv",
            "year",
            {"authors": ("Authors", BLUE)},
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
                "via_phabricator": ("Reviewed on Phabricator", BLUE),
                "via_github_pr": ("GitHub PR", ORANGE),
                "no_review_link": ("No review link", AQUA),
            },
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Lines of code (no blanks or comments), end of year",
            "git/loc_yearly.csv",
            "year",
            {"src_code": ("Sources", BLUE), "test_code": ("Tests", ORANGE)},
            unit="short",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Registered checks (incl. aliases), end of year",
            "git/loc_yearly.csv",
            "year",
            {"checks": ("Checks", BLUE)},
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "LLVM commits with an AI-assistance trailer per year",
            "git/llvm_yearly.csv",
            "year",
            {"ai_disclosed": ("Assisted-by / Co-authored-by AI", YELLOW)},
        ),
        12,
        8,
    )

    annotation = {
        "datasource": DS,
        "enable": True,
        "iconColor": "#898781",
        "name": "LLVM milestones",
        "target": {
            "refId": "Anno",
            "datasource": DS,
            "type": "csv",
            "source": "inline",
            "parser": "backend",
            "format": "table",
            "data": MILESTONES,
            "columns": [
                {"selector": "time", "text": "time", "type": "timestamp"},
                {"selector": "text", "text": "text", "type": "string"},
            ],
        },
    }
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
        "time": {"from": "2023-09-01T00:00:00.000Z", "to": "now"},
        "timepicker": {},
        "templating": {"list": []},
        "annotations": {"list": [annotation]},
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
