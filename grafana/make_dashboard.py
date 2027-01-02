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
from pathlib import Path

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
LOG_SCALE = "Log scale."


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
        self.reserved_ids = {12, 13, 20, 22}

    def add(self, panel, w, h, *, panel_id=None):
        if self.x + w > 24:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        # Keep existing links valid when removing panels or inserting new ones.
        if panel_id is None:
            while self.next_id in self.reserved_ids:
                self.next_id += 1
            panel_id = self.next_id
            self.next_id += 1
        self.reserved_ids.add(panel_id)
        panel["id"] = panel_id
        panel["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        self.panels.append(panel)

    def row(self, title, *, panel_id=None):
        self.x, self.y = 0, self.y + self.row_h
        self.row_h = 0
        self.add(
            {"type": "row", "title": title, "collapsed": False, "panels": []},
            24,
            1,
            panel_id=panel_id,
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


def count_stat(title, csv, time_col, description=""):
    """How many rows fall in the time range, e.g. PRs opened in it. The
    sparkline is their running count from the start of the range, and the
    value is where it ends."""
    panel = stat(title, csv, time_col, "unused", description=description)
    panel["targets"] = [query(csv, [(time_col, "Time", "timestamp")], [("1", "Row")])]
    panel["transformations"] += [
        {"id": "sortBy", "options": {"sort": [{"field": "Time"}]}},
        {
            "id": "calculateField",
            "options": {
                "mode": "cumulativeFunctions",
                "cumulative": {"field": "Row", "reducer": "sum"},
                "alias": title,
            },
        },
    ]
    panel["options"]["reduceOptions"]["fields"] = f"/^{re.escape(title)}$/"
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
        "title": "Reviewers: PRs reviewed",
        "description": "PRs each person reviewed: approved, requested changes or left a "
        "review comment. Counted by the year the PR was opened. Authors and"
        " bots don't count.",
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


FEEDBACK = (
    "Feedback is the first review or comment from anyone but the "
    "author, not only maintainers. Bots don't count."
)
REGULAR_REVIEWERS = "Reviewers (3+ PRs reviewed per month)"
SNAPSHOT = "Taken at the end of each year; the current year shows today."
# Matches SRC_PATHS and TEST_PATHS in collect/git_metrics.py.
CLANG_TIDY_PATHS = (
    "Sources: clang-tools-extra/clang-tidy. Tests: "
    "clang-tools-extra/test/clang-tidy and unittests/clang-tidy."
)


def activity_heatmap(
    title,
    description,
    csv,
    person,
    column,
    label,
    thresholds,
    *,
    limit,
):
    # Rank after the time filter so zooming in also changes the selected people.
    cols = [
        ("date", "Time", "timestamp"),
        ("period", "Month", "string"),
        (person.lower(), person, "string"),
        (column, label, "number"),
    ]
    colors = ("#292e36", "#214a78", "#2767a3", "#3987e5", "#84b9f3", "#cce3fd")
    steps = [
        {"color": color, "value": value}
        for color, value in zip(colors, (None, *thresholds))
    ]
    scale = "".join(
        f'<span><i style="background-color:{color}"></i>{caption}</span>'
        for color, caption in zip(colors, ["0", *(f"{v}+" for v in thresholds)])
    )
    template = Path(__file__).with_name("heatmap.html").read_text()
    return {
        "type": "marcusolsson-dynamictext-panel",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": [query(csv, cols)],
        "transformations": [
            in_time_range(),
            {
                "id": "groupingToMatrix",
                "options": {
                    "rowField": person,
                    "columnField": "Month",
                    "valueField": label,
                    "emptyValue": "zero",
                },
            },
            {
                "id": "calculateField",
                "options": {
                    "mode": "reduceRow",
                    "reduce": {"reducer": "sum"},
                    "alias": "Total",
                },
            },
            # The stable sort by total preserves alphabetical order for ties.
            {
                "id": "sortBy",
                "options": {"sort": [{"field": f"{person}\\Month", "desc": False}]},
            },
            {"id": "sortBy", "options": {"sort": [{"field": "Total", "desc": True}]}},
            {"id": "limit", "options": {"limitField": limit}},
            {
                "id": "organize",
                "options": {
                    "excludeByName": {"Total": True},
                    "renameByName": {f"{person}\\Month": person},
                },
            },
        ],
        "options": {
            "renderMode": "allRows",
            "editor": {"language": "handlebars", "format": "none"},
            "editors": ["styles"],
            "content": template.replace("PERSON", person)
            .replace("LABEL", label)
            .replace("LEGEND", scale),
            "styles": Path(__file__).with_name("heatmap.css").read_text(),
        },
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
                "decimals": 0,
            },
            "overrides": [],
        },
    }


def reviewer_heatmap():
    return activity_heatmap(
        "Review activity",
        "Above the heatmap, choose a preset or type a positive whole number "
        "and press Enter. Ranked by the sum of monthly PR counts in the "
        "selected range, with ties sorted by login. Each PR counts once per "
        "reviewer per month. Gray means zero. The current month is partial.",
        "prs/reviewer_activity.csv",
        "Reviewer",
        "reviewed",
        "PRs",
        (1, 3, 10, 20, 40),
        limit="${reviewers}",
    )


def heatmap_limit(name, label):
    # Enter picks the first matching preset. Put 1 and 2 before 10 and 25.
    sizes = ["1", "2", "5", "10", "15", "25", "50", "100"]
    default = "15"
    return {
        "type": "custom",
        "name": name,
        "label": label,
        "query": ",".join(sizes),
        "current": {"text": default, "value": default},
        "options": [{"text": n, "value": n, "selected": n == default} for n in sizes],
        "allowCustomValue": True,
        "multi": False,
        "includeAll": False,
        "hide": 2,
    }


def heatmap_controls(layout, variable, first_id):
    """Keep the editable count and quick picks next to their heatmap."""
    for offset, (mode, width) in enumerate([("minimize", 7), ("button", 17)]):
        layout.add(
            {
                "type": "volkovlabs-variable-panel",
                "title": "",
                "transparent": True,
                # With no targets Grafana inserts a default Infinity query.
                "targets": [{"refId": "A", "hide": True}],
                "options": {
                    "variable": variable,
                    "displayMode": mode,
                    "showLabel": mode == "minimize",
                    "customValue": True,
                    "padding": 17 if mode == "minimize" else 15,
                },
            },
            width,
            2,
            panel_id=first_id + offset,
        )


def commit_heatmap():
    return activity_heatmap(
        "Commit activity",
        "Above the heatmap, choose a preset or type a positive whole "
        "number and press Enter. Ranked by "
        "total commits in the selected range. Ties are "
        "sorted by author name. Each cell shows one month. Each row uses the "
        "merged PR author's GitHub login. For unlinked commits we reuse a "
        "unique login for that Git name when available, otherwise we show "
        "the Git name. Each commit touching clang-tidy sources, tests or "
        "clang-tidy-vs counts once. Bots are excluded. "
        "Gray means zero. The current month is partial.",
        "git/commit_activity.csv",
        "Author",
        "commits",
        "Commits",
        (1, 2, 5, 10, 20),
        limit="${commit_authors}",
    )


def line_metrics(layout, monthly, metrics, w=12):
    """Monthly lines with points, one w-wide panel each. metrics: (panel id,
    title, column, unit, legend label, color, description)."""
    for panel_id, title, column, unit, label, color, description in metrics:
        panel = timeseries(
            title,
            monthly,
            "date",
            {column: (label, color)},
            unit=unit,
            description=f"{description} Bots, unknown accounts and self-reviews "
            "don't count. The current month is partial.",
        )
        defaults = panel["fieldConfig"]["defaults"]
        defaults["custom"].update(showPoints="always", spanNulls=False)
        defaults["decimals"] = 1 if unit == "percent" else 0
        layout.add(panel, w, 8, panel_id=panel_id)


# The panels below keep the ids they had in one "Community Health" section,
# so links to them keep working.
def reviewer_panels(layout):
    """Who reviews, and how much."""
    monthly = "prs/community_monthly.csv"
    line_metrics(
        layout,
        monthly,
        [
            (
                17,
                "Active reviewers",
                "active_reviewers",
                "none",
                "Reviewed at least 3 distinct PRs",
                BLUE,
                "People who reviewed 3+ PRs that month.",
            )
        ],
        w=8,
    )
    layout.add(
        timeseries(
            "Reviewers by PR count",
            monthly,
            "date",
            {
                "reviewers_1_2": ("1–2 PRs", "#234f84"),
                "reviewers_3_9": ("3–9 PRs", "#347ac7"),
                "reviewers_10_19": ("10–19 PRs", "#77b5f6"),
                "reviewers_20_plus": ("20+ PRs", "#cce3fd"),
            },
            bars=True,
            stack=True,
            description="Reviewers each month, grouped by how many PRs they reviewed. All "
            "reviewers count regardless of the heatmap limit. The current month "
            "is partial.",
        ),
        8,
        8,
        panel_id=15,
    )
    layout.add(pr_authors_and_reviewers(), 8, 8, panel_id=21)
    heatmap_controls(layout, "reviewers", 37)
    layout.add(reviewer_heatmap(), 24, 20, panel_id=14)
    layout.add(reviewers_table(), 24, 12, panel_id=24)


def concentration_panels(layout):
    """Whether the reviews rest on a few people."""
    monthly = "prs/community_monthly.csv"
    review_rules = (
        "A reviewer counts once per PR per month. Any code review counts: "
        "approve, request changes or a line comment, even if dismissed "
        "later. A plain PR comment doesn't. Self-reviews, bots and unknown "
        "accounts don't count. The current month is partial."
    )
    for panel_id, title, column, color, unit, decimals, description in [
        (
            33,
            "Effective reviewers",
            "effective_reviewers",
            AQUA,
            "none",
            2,
            (
                "How many people really share the reviews. Three people with equal "
                "shares give 3. One person doing almost everything gives about 1."
            ),
        ),
        (
            34,
            "LOC per effective reviewer",
            "loc_per_effective_reviewer",
            ORANGE,
            "locale",
            0,
            (
                "clang-tidy source lines at the end of the month, divided by "
                "effective reviewers. Tests, comments and blank lines don't count."
            ),
        ),
    ]:
        panel = timeseries(
            f"{title} = {FORMULAS[title]}",
            monthly,
            "date",
            {column: (title, color)},
            unit=unit,
            description=f"{description}\n\n{review_rules}",
        )
        defaults = panel["fieldConfig"]["defaults"]
        defaults["custom"].update(showPoints="always", spanNulls=False)
        defaults["decimals"] = decimals
        panel["options"]["legend"]["showLegend"] = False
        layout.add(panel, 12, 8, panel_id=panel_id)
    line_metrics(
        layout,
        monthly,
        [
            (
                18,
                "PRs reviewed only by the top 3",
                "top3_only_pct",
                "percent",
                "Share of PRs reviewed only by the three busiest reviewers",
                VIOLET,
                "Share of PRs reviewed that month only by its 3 busiest reviewers.",
            )
        ],
    )
    layout.add(
        timeseries(
            "Merged PRs by approver count",
            monthly,
            "date",
            {
                "merged_0_approvers": ("0", ORANGE),
                "merged_1_approver": ("1", BLUE),
                "merged_2_approvers": ("2", AQUA),
                "merged_3_plus_approvers": ("3+", VIOLET),
            },
            bars=True,
            stack=True,
            description="Merged PRs by merge month, split by how many people "
            "approved them before the merge. Dismissed approvals don't count, and "
            "repeat approvals count once. The author, bots and unknown accounts "
            "don't count. The current month is partial.",
        ),
        12,
        8,
        panel_id=16,
    )
    layout.add(top_share_panel(), 24, 8, panel_id=23)


def stale_prs_panel():
    return timeseries(
        "PRs open for over 90 days",
        "prs/backlog_daily.csv",
        "at",
        {
            "open_non_draft_90d": ("Non-draft PRs > 90 days", ORANGE),
            "unreviewed_non_draft_90d": ("Of those, never reviewed", BLUE),
        },
        description="Non-draft PRs open longer than 90 days. Age counts from opening, "
        "so some may still be active. Past days use today's draft status.",
    )


def pr_authors_and_reviewers():
    return timeseries(
        "PR authors and reviewers",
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
        description="Bars: people who opened a PR that month, first-time or repeat. "
        "Data starts in September 2023, so early months count everyone as "
        "first-time. Line: people who reviewed 3+ PRs opened that month, "
        "not counting their own.",
    )


def top_share_panel():
    panel = timeseries(
        "Top reviewers' share of reviews",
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
        description="Share of the month's reviews done by its N busiest reviewers, one "
        "line per N. A review is one reviewer on one PR opened that month.",
    )
    # Tooltip rows in the same top-to-bottom order as the lines.
    panel["options"]["tooltip"]["sort"] = "desc"
    panel["fieldConfig"]["defaults"].update(decimals=0, max=100)
    return panel


# Shown in the panel titles, so the chart explains itself.
FORMULAS = {
    "Effective reviewers": "1 / Σ (review share)²",
    "LOC per effective reviewer": "source LOC / effective reviewers",
}


def dashboard():
    L = Layout()
    L.row("Review queue")
    for title, col, desc in [
        ("Open PRs", "open", "Drafts included."),
        (
            "Open PRs > 30d",
            "open_older_30d",
            "Open longer than 30 days. Drafts included.",
        ),
        (
            "Never reviewed",
            "open_no_review",
            "Open PRs with no review yet. Drafts included.",
        ),
    ]:
        L.add(stat(title, "prs/backlog_daily.csv", "at", col, description=desc), 6, 4)
    L.add(
        count_stat(
            "PRs opened",
            "prs/prs.csv",
            "created",
            description="PRs opened in the range, drafts and closed PRs included.",
        ),
        6,
        4,
    )
    L.add(
        timeseries(
            "Open PRs",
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
    L.add(stale_prs_panel(), 24, 8, panel_id=19)
    L.add(
        timeseries(
            "PRs opened by month",
            "prs/monthly.csv",
            "date",
            {
                "merged": ("Merged", BLUE),
                "closed_unmerged": ("Closed without merge", ORANGE),
                "still_open": ("Still open", YELLOW),
            },
            bars=True,
            stack=True,
            description="PRs opened each month. Colors show what happened to them by today."
            " Recent months still have many open PRs.",
        ),
        24,
        9,
    )
    L.add(
        timeseries(
            "Time to first feedback",
            "prs/monthly.csv",
            "date",
            percentiles("first_response_h"),
            unit="h",
            log=True,
            fill=0,
            description=f"For PRs opened that month. {FEEDBACK} {LOG_SCALE}",
        ),
        8,
        8,
    )
    L.add(
        timeseries(
            "Time to merge",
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
            "No feedback in a week",
            "prs/monthly.csv",
            "date",
            {"pct_no_response_7d": ("% of PRs opened that month", BLUE)},
            unit="percent",
            bars=True,
            description=f"Share of PRs with no feedback in their first 7 days. {FEEDBACK} "
            f"The current month only has PRs that are already 7 days old.",
        ),
        8,
        8,
    )

    L.row("Reviewers")
    reviewer_panels(L)
    L.row("Review concentration", panel_id=35)
    concentration_panels(L)

    L.row("Contributors and code")
    # Yearly git charts show the full history from 2016. The monthly heatmap
    # follows the time picker, like Review activity.
    L.add(
        barchart(
            "Commit authors",
            "git/yearly.csv",
            "period",
            {
                "authors - new_authors": ("Repeat commit authors", BLUE),
                "new_authors": ("First commit authors", ORANGE),
            },
            stack=True,
            inputs=["authors", "new_authors"],
            description="People with at least one commit to clang-tidy code or tests that "
            "year. Bots don't count. First commit authors made their first "
            "clang-tidy commit that year. In the SVN era the author comes from "
            "'Patch by' lines.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Commit authors by commit count",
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
            description="Same people as on the left, split by how many commits they made "
            "that year.",
        ),
        12,
        8,
    )
    heatmap_controls(L, "commit_authors", 39)
    L.add(commit_heatmap(), 24, 20, panel_id=36)
    L.add(
        barchart(
            "Commits to code and tests",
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
            description="All commits that year, split by where they were reviewed. A commit"
            " linked to both Phabricator and GitHub counts as GitHub PR.",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Checks",
            "git/loc_yearly.csv",
            "year",
            {"checks": ("Checks", BLUE)},
            description=f"Registered checks, aliases included. {SNAPSHOT}",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Lines of code",
            "git/loc_yearly.csv",
            "year",
            {"src_code": ("Source LOC", BLUE), "test_code": ("Test LOC", ORANGE)},
            unit="short",
            stack=True,
            description=f"Code lines in sources and tests, C/C++ and Python. Blank lines and"
            f" comments don't count. {SNAPSHOT} {CLANG_TIDY_PATHS}",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Lines of code: net change",
            "git/monthly.csv",
            "period",
            {
                "src_added - src_deleted": ("Source LOC", BLUE),
                "test_added - test_deleted": ("Test LOC", ORANGE),
            },
            unit="short",
            stack=True,
            inputs=["src_added", "src_deleted", "test_added", "test_deleted"],
            description=f"Lines added minus lines deleted that month in C/C++ and Python "
            f"files, from git diffs. Unlike the yearly chart, blank lines and "
            f"comments count. {CLANG_TIDY_PATHS}",
        ),
        12,
        8,
    )
    L.add(
        barchart(
            "Commits by kind",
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
            description="Each commit is classified by an AI agent from its message, files "
            "and release note.\n\n- Feature: new functionality in a check or "
            "the tool.\n- False positive fix: a check stops warning on correct "
            "code.\n- False negative fix: a check starts catching code it "
            "missed.\n- Other bug fix: crashes, broken fix-its, wrong "
            "messages.\n- Refactoring / NFC: nothing users see.\n- Revert: any "
            "revert.\n- Other: renamed or removed checks.\n\nNew commits stay "
            "unclassified until the next agent run. Rules: "
            "prompts/classify-batch.md.",
        ),
        24,
        9,
    )

    return {
        "uid": "clang-tidy-metrics",
        "title": "clang-tidy metrics",
        "description": "Review load, reviewers, contributors and code size of clang-tidy in llvm/llvm-project.",
        "tags": ["clang-tidy", "llvm"],
        "timezone": "utc",
        "editable": False,
        "graphTooltip": 1,
        "schemaVersion": 41,
        "refresh": "",
        "time": {"from": PR_DATA_START, "to": "now"},
        "timepicker": {"quick_ranges": QUICK_RANGES},
        "templating": {
            "list": [
                heatmap_limit("reviewers", "Top reviewers"),
                heatmap_limit("commit_authors", "Top commit authors"),
            ]
        },
        "annotations": {"list": []},
        "links": [],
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
