import csv
import unittest
from collections import Counter

from collect.common import GIT_DATA, PRS_DATA
from collect.git_metrics import commit_activity
from grafana.make_dashboard import dashboard


class CommitActivityTest(unittest.TestCase):
    def test_independent_heatmap_limits(self):
        config = dashboard()
        variables = {v["name"]: v for v in config["templating"]["list"]}
        panels = {p["title"]: p for p in config["panels"]}
        for title, name in [
            ("Commit activity", "commit_authors"),
            ("Review activity", "reviewers"),
        ]:
            limit = variables[name]
            self.assertEqual(limit["hide"], 2)
            self.assertEqual(limit["current"]["value"], "15")
            self.assertTrue(limit["allowCustomValue"])
            self.assertIn("100", limit["query"].split(","))
            options = panels[title]["options"]
            self.assertNotIn("perPage", options)
            self.assertEqual(options["renderMode"], "allRows")
            steps = panels[title]["transformations"]
            ids = [step["id"] for step in steps]
            matrix = steps[ids.index("groupingToMatrix")]["options"]
            self.assertEqual(matrix["columnField"], "Month")
            self.assertIn("row." + matrix["rowField"], options["content"])
            self.assertNotIn("transpose", ids)
            i = ids.index("limit")
            self.assertLess(ids.index("filterByValue"), i)
            self.assertEqual(steps[i - 1]["options"]["sort"][0]["field"], "Total")
            self.assertEqual(steps[i]["options"]["limitField"], "${" + name + "}")
            controls = [
                p
                for p in config["panels"]
                if p["type"] == "volkovlabs-variable-panel"
                and p["options"]["variable"] == name
            ]
            self.assertEqual(
                [p["options"]["displayMode"] for p in controls], ["minimize", "button"]
            )
            self.assertTrue(controls[0]["options"]["customValue"])
            for panel in controls:
                pos = panel["gridPos"]
                self.assertEqual(pos["y"] + pos["h"], panels[title]["gridPos"]["y"])

    def test_calendar_months_and_bot_filter(self):
        commits = [
            {"date": "2015-12-31", "author": "sam"},
            {"date": "2016-01-01", "author": "sam"},
            {"date": "2016-01-31", "author": "sam"},
            {"date": "2016-01-31", "author": "alex"},
            {"date": "2016-02-01", "author": "sam"},
            {"date": "2016-02-02", "author": "ci[bot]"},
        ]
        commits = [dict(c, pr="") for c in commits]
        rows = commit_activity(commits, [], 2016)
        self.assertEqual(rows, commit_activity(reversed(commits), [], 2016))
        self.assertEqual(
            [(r["date"], r["author"], r["commits"]) for r in rows],
            [
                ("2016-01-01", "alex", 1),
                ("2016-01-01", "sam", 2),
                ("2016-02-01", "sam", 1),
            ],
        )

    def test_login_aliases_and_ambiguous_names(self):
        prs = [
            {
                "number": "1",
                "author": "AlexDev",
                "merged": "2026-01-01",
                "merged_by": "other",
            },
            {"number": "2", "author": "samGH", "merged": "2026-01-02"},
            {"number": "3", "author": "ghost", "merged": "2026-01-02"},
            {"number": "4", "author": "other", "merged": ""},
        ]
        commits = [
            {"date": "2026-01-01", "author": name, "pr": number}
            for name, number in [
                ("alex", "1"),
                ("alex", ""),
                ("a. dev", "1"),
                ("shared", "1"),
                ("shared", "2"),
                ("shared", ""),
                ("unknown", "3"),
                ("unmerged", "4"),
            ]
        ]
        rows = commit_activity(commits, prs, 2016)
        self.assertEqual(rows, commit_activity(reversed(commits), reversed(prs), 2016))
        self.assertEqual(
            {r["author"]: r["commits"] for r in rows},
            {"AlexDev": 4, "samGH": 1, "shared": 1, "unknown": 1, "unmerged": 1},
        )

    def test_monthly_commit_totals_before_dashboard_ranking(self):
        with (
            open(f"{GIT_DATA}/commits.csv", newline="") as f,
            open(f"{PRS_DATA}/prs.csv", newline="") as prs,
        ):
            rows = commit_activity(csv.DictReader(f), csv.DictReader(prs), 2016)
        commits = Counter()
        for row in rows:
            commits[row["period"]] += row["commits"]
        with open(f"{GIT_DATA}/monthly.csv", newline="") as f:
            monthly = list(csv.DictReader(f))
        self.assertEqual(
            commits, Counter({r["period"]: int(r["commits"]) for r in monthly})
        )
