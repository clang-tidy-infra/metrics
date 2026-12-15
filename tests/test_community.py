import unittest

from collect.pr_metrics import backlog, community_months, enrich, ts


def pr(number, author, created, reviews=(), draft=False):
    return {
        "number": number,
        "author": {"login": author},
        "createdAt": created,
        "closedAt": None,
        "mergedAt": None,
        "isDraft": draft,
        "additions": 0,
        "deletions": 0,
        "comments": {"nodes": []},
        "reviews": {
            "nodes": [
                {"author": {"login": name}, "submittedAt": at, "state": "APPROVED"}
                for name, at in reviews
            ]
        },
    }


class CommunityTest(unittest.TestCase):
    def test_effective_reviewers(self):
        now = ts("2024-04-10T00:00:00Z")
        jan = "2024-01-02T00:00:00Z"
        feb = "2024-02-04T00:00:00Z"
        mar = "2024-03-01T00:00:00Z"
        first = pr(
            1,
            "owner",
            jan,
            [(name, jan) for name in ("a", "a", "b", "c", "owner", "ghost", "ci[bot]")]
            + [("a", feb), ("b", feb), ("c", mar)],
        )
        first["reviews"]["nodes"][0]["state"] = "COMMENTED"
        first["reviews"]["nodes"][1]["state"] = "COMMENTED"
        first["reviews"]["nodes"][2]["state"] = "CHANGES_REQUESTED"
        first["reviews"]["nodes"][3]["state"] = "DISMISSED"
        first["comments"]["nodes"].append({"author": {"login": "d"}, "createdAt": jan})
        prs = [enrich(first, now), enrich(pr(2, "owner", jan, [("a", feb)]), now)]
        rows, _ = community_months(
            prs, now, {"2024-01": 300, "2024-02": 900, "2024-04": 500}
        )
        # January has three equal reviewers on one PR. In February the
        # shares are 2/3 and 1/3. March has no LOC and April has no reviews.
        self.assertEqual(
            [(r["effective_reviewers"], r["loc_per_effective_reviewer"]) for r in rows],
            [(3, 100), (1.8, 500), (1, ""), ("", "")],
        )

    def test_retention_with_a_break_and_partial_month(self):
        now = ts("2024-05-15T00:00:00Z")
        created = "2024-01-01T00:00:00Z"
        reviews = [
            (name, f"2024-{month:02}-02T00:00:00Z")
            for month, names in enumerate(["ab", "bc", "", "a", "b"], 1)
            for name in names
        ]
        prs = [enrich(pr(i, "owner", created, reviews), now) for i in range(3)]
        rows, _ = community_months(prs, now)
        self.assertEqual(
            [
                (
                    r["retained_reviewers"],
                    r["new_or_returning_reviewers"],
                    r["no_longer_active_reviewers"],
                )
                for r in rows
            ],
            [("", "", ""), (1, 1, 1), (0, 0, 2), (0, 1, 0), ("", "", "")],
        )

    def test_distinct_prs_and_exclusive_reviews(self):
        now = ts("2024-04-01T00:00:00Z")
        created = "2023-12-01T00:00:00Z"
        at = "2024-02-01T00:00:00Z"
        groups = [("a", "b", "c", "d"), ("a", "b", "b", "c"), ("a",), ("ci[bot]",)]
        prs = [
            enrich(pr(i, "owner", created, [(r, at) for r in names]), now)
            for i, names in enumerate(groups)
        ]
        rows, _ = community_months(prs, now)
        row = rows[2]
        self.assertEqual(row["period"], "2024-02")
        self.assertEqual(row["active_reviewers"], 1)
        self.assertEqual(row["reviewed_prs"], 3)
        self.assertEqual(row["top3_only_prs"], 2)
        self.assertEqual(row["top3_only_pct"], 66.7)

    def test_reviewer_depth_and_monthly_heatmap(self):
        now = ts("2024-02-10T00:00:00Z")
        at = "2024-01-02T00:00:00Z"
        sizes = (1, 2, 3, 9, 10, 19, 20, 21)
        prs = []
        for i in range(max(sizes)):
            reviews = [(f"r{n}", at) for n in sizes if i < n]
            reviews += [("r1", at), ("owner", at), ("ci[bot]", at)] if i == 0 else []
            prs.append(enrich(pr(i, "owner", at, reviews), now))
        rows, activity = community_months(prs, now)
        self.assertEqual([r["reviewed"] for r in activity], list(reversed(sizes)))
        for suffix in ("1_2", "3_9", "10_19", "20_plus"):
            self.assertEqual(rows[0]["reviewers_" + suffix], 2)
            self.assertEqual(rows[1]["reviewers_" + suffix], 0)
        self.assertEqual(community_months(prs[::-1], now), (rows, activity))

    def test_distinct_approvers_before_merge(self):
        now = ts("2024-03-01T00:00:00Z")
        at = "2024-01-31T00:00:00Z"
        merged = "2024-02-02T00:00:00Z"
        prs = []
        for i in range(5):
            reviews = [(f"r{j}", at) for j in range(i)] * 2
            reviews += [
                ("owner", at),
                ("ci[bot]", at),
                ("ghost", at),
                ("late", "2024-02-03T00:00:00Z"),
                ("x", at),
                ("y", at),
                ("z", at),
            ]
            raw = pr(i, "owner", at, reviews)
            raw["mergedAt"] = raw["closedAt"] = merged
            for review, state in zip(
                raw["reviews"]["nodes"][-3:],
                ["COMMENTED", "CHANGES_REQUESTED", "DISMISSED"],
            ):
                review["state"] = state
            prs.append(enrich(raw, now))
        prs.append(enrich(pr(6, "owner", at, [("a", at)]), now))
        rows, _ = community_months(prs, now)
        fields = [
            "merged_0_approvers",
            "merged_1_approver",
            "merged_2_approvers",
            "merged_3_plus_approvers",
        ]
        self.assertEqual([rows[0][k] for k in fields], [0, 0, 0, 0])
        self.assertEqual([rows[1][k] for k in fields], [1, 1, 1, 2])

    def test_old_non_drafts(self):
        now = ts("2024-04-01T18:00:00Z")
        created = "2024-01-01T00:00:00Z"
        raw = [
            pr(1, "a", created, [("b", "2024-04-01T12:00:00Z")]),
            pr(2, "b", created, draft=True),
            pr(3, "c", "2024-01-02T18:00:00Z"),
        ]
        rows = backlog([enrich(p, now) for p in raw], now, daily=True)
        self.assertEqual(rows[-2]["at"], "2024-03-31")
        self.assertEqual(rows[-1]["open_non_draft_90d"], 1)
        self.assertEqual(rows[-1]["unreviewed_non_draft_90d"], 0)
        self.assertEqual(rows[-2]["unreviewed_non_draft_90d"], 1)

    def test_month_boundary(self):
        now = ts("2024-01-10T00:00:00Z")
        dec = "2023-12-31T23:59:59Z"
        jan = "2024-01-01T00:00:00Z"
        prs = [
            enrich(pr(1, "a", dec, [("b", dec), ("b", jan)]), now),
            enrich(pr(2, "c", jan), now),
        ]
        rows, _ = community_months(prs, now)
        self.assertEqual([r["period"] for r in rows], ["2023-12", "2024-01"])
        self.assertEqual([r["reviewed_prs"] for r in rows], [1, 1])
