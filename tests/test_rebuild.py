"""Rebuild the saved PR snapshot twice without touching the working tree."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class RebuildTest(unittest.TestCase):
    def test_offline_rebuild(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in (
                "Makefile",
                "collect/__init__.py",
                "collect/common.py",
                "collect/git_metrics.py",
                "collect/pr_metrics.py",
                "data/cache/prs.jsonl",
                "data/cache/prs.jsonl.asof",
                "data/git/loc_monthly.csv",
                "data/git/commits.csv",
                "grafana/heatmap.css",
                "grafana/heatmap.html",
                "grafana/make_dashboard.py",
            ):
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, work / name)

            def build(seed, zone):
                (work / "grafana/dashboards").mkdir()
                subprocess.run(
                    ["make", "rebuild-prs"],
                    cwd=work,
                    env=dict(os.environ, PYTHONHASHSEED=seed, TZ=zone),
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                return {
                    path.relative_to(work): path.read_bytes()
                    for pattern in (
                        "data/prs/*.csv",
                        "data/git/commit_activity.csv",
                        "grafana/dashboards/*.json",
                    )
                    for path in work.glob(pattern)
                }

            first = build("123", "Pacific/Honolulu")
            self.assertIn(Path("data/prs/reviewer_activity.csv"), first)
            self.assertIn(Path("data/git/commit_activity.csv"), first)
            self.assertIn(Path("grafana/dashboards/clang-tidy-metrics.json"), first)
            shutil.rmtree(work / "data/prs")
            (work / "data/git/commit_activity.csv").unlink()
            shutil.rmtree(work / "grafana/dashboards")
            second = build("7441", "Asia/Tokyo")
            self.assertEqual(first.keys(), second.keys())
            for name, content in first.items():
                self.assertTrue(content == second[name], str(name))
