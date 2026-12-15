import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from collect.git_metrics import loc_monthly


class MonthlyLocTest(unittest.TestCase):
    def test_utc_boundary_and_partial_month(self):
        with tempfile.TemporaryDirectory() as repo:

            def commit(at, source):
                path.write_text(source)
                subprocess.run(["git", "add", "."], cwd=repo, check=True)
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=test@example.org",
                        "commit",
                        "--quiet",
                        "--no-gpg-sign",
                        "-m",
                        "test",
                    ],
                    cwd=repo,
                    check=True,
                    env=dict(os.environ, GIT_AUTHOR_DATE=at, GIT_COMMITTER_DATE=at),
                )

            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            path = Path(repo) / "clang-tools-extra/clang-tidy/check.cpp"
            path.parent.mkdir(parents=True)
            test = Path(repo) / "clang-tools-extra/test/clang-tidy/check.cpp"
            test.parent.mkdir(parents=True)
            test.write_text("int test;\n")
            commit("2023-09-30T23:59:59Z", "// comment\n\nint a;\n")
            commit("2023-10-01T00:00:00Z", "int a;\nint b;\n")
            commit("2023-12-01T01:00:00+0300", "int a;\nint b;\nint c;\n")
            rows = loc_monthly(repo)
            self.assertEqual(
                [(r["date"], r["src_code"]) for r in rows],
                [("2023-09-30", 1), ("2023-10-31", 2), ("2023-11-30", 3)],
            )
