from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import artifact_which


DEMO = Path(__file__).resolve().parents[1] / "examples" / "rerun.json"
BASE = ["--repo", "example-org/example-repo", "--run", "42", "--name", "test-report"]


class ArtifactWhichTests(unittest.TestCase):
    def run_main(self, extras):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = artifact_which.main([*BASE, *extras])
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_demo_refuses_to_guess(self):
        code, output, stderr = self.run_main(["--from-json", str(DEMO), "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        report = json.loads(output)
        self.assertEqual(report["status"], "ambiguous")
        self.assertIsNone(report["selected_id"])
        self.assertEqual([item["id"] for item in report["matches"]], [202, 201])

    def test_exact_id_selects_even_if_older(self):
        code, output, _ = self.run_main(["--from-json", str(DEMO), "--id", "201"])
        self.assertEqual(code, 0)
        self.assertIn("Selected 201: https://github.com/example-org/example-repo/actions/runs/42/artifacts/201", output)
        self.assertNotIn("Selected 202", output)

    def test_missing_id_stays_unselected(self):
        code, output, _ = self.run_main(["--from-json", str(DEMO), "--id", "203", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["status"], "missing_selection")

    def test_expired_id_is_not_selected_and_only_available_match_is_unique(self):
        rows = artifact_which.local_rows(DEMO)
        rows[1]["expired"] = True
        with patch.object(artifact_which, "local_rows", return_value=rows):
            code, output, _ = self.run_main(["--from-json", str(DEMO), "--id", "202", "--json"])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(output)["status"], "expired_selection")
            code, output, _ = self.run_main(["--from-json", str(DEMO), "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output)["selected_id"], 201)

    def test_ignores_other_names_and_refuses_wrong_run(self):
        rows = artifact_which.local_rows(DEMO)
        rows[0]["name"] = "different-artifact"
        with patch.object(artifact_which, "local_rows", return_value=rows):
            code, output, _ = self.run_main(["--from-json", str(DEMO), "--id", "201", "--json"])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(output)["status"], "missing_selection")
            rows[1]["workflow_run"] = {"id": 43}
            code, _, stderr = self.run_main(["--from-json", str(DEMO)])
            self.assertEqual(code, 2)
            self.assertIn("not from run 42", stderr)

    def test_bad_digest_and_duplicate_id_are_input_errors(self):
        rows = artifact_which.local_rows(DEMO)
        with patch.object(artifact_which, "local_rows", return_value=rows):
            rows[1]["digest"] = "some-digest"
            code, _, stderr = self.run_main(["--from-json", str(DEMO)])
            self.assertEqual(code, 2)
            self.assertIn("invalid SHA-256 digest", stderr)
            rows[1] = rows[0]
            code, _, stderr = self.run_main(["--from-json", str(DEMO)])
            self.assertEqual(code, 2)
            self.assertIn("appeared twice", stderr)

    def test_live_pages_use_only_get_and_find_matches_on_each_page(self):
        template = artifact_which.local_rows(DEMO)[0]
        rows = [{**template, "id": artifact_id} for artifact_id in range(1, 102)]
        pages = [
            subprocess.CompletedProcess([], 0, json.dumps({"total_count": 101, "artifacts": chunk}), "")
            for chunk in (rows[:100], rows[100:])
        ]
        with patch.object(artifact_which.subprocess, "run", side_effect=pages) as call:
            code, output, _ = self.run_main(["--id", "101", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["selected_id"], 101)
        self.assertEqual(call.call_count, 2)
        for index, invocation in enumerate(call.call_args_list, 1):
            self.assertEqual(invocation.args[0], [
                "gh", "api", "--hostname", "github.com", "--method", "GET",
                f"repos/example-org/example-repo/actions/runs/42/artifacts?name=test-report&per_page=100&page={index}",
            ])

    def test_api_failure_does_not_return_success(self):
        result = subprocess.CompletedProcess([], 1, "", "gh: Not Found (HTTP 404)")
        with patch.object(artifact_which.subprocess, "run", return_value=result):
            code, output, stderr = self.run_main([])
        self.assertEqual(code, 2)
        self.assertEqual(output, "")
        self.assertIn("HTTP 404", stderr)


if __name__ == "__main__":
    unittest.main()
