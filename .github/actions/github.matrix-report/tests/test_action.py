import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ACTION = yaml.safe_load((Path(__file__).resolve().parents[1] / "action.yaml").read_text())
STEPS = {step["id"]: step for step in ACTION["runs"]["steps"]}


class MatrixReport(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.root = Path(temporary.name)
    self.env = {
      **os.environ,
      "RUNNER_TEMP": str(self.root),
      "GITHUB_OUTPUT": str(self.root / "outputs"),
      "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
      "ID_LABEL": "Directory",
      "TITLE": "Terraform Integration",
      "TABLE_ENABLED": ACTION["inputs"]["table_enabled"]["default"],
      "MAX_COMMENT_BYTES": STEPS["render"]["env"]["MAX_COMMENT_BYTES"],
      "RUN_URL": "https://example.com/run",
    }

  def run_step(self, step, **env):
    return subprocess.run(
      ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", STEPS[step]["run"]],
      env={**self.env, **env}, text=True, capture_output=True,
    )

  def collect(self, job, checks, target="modules/example", status="success"):
    result = self.run_step("collect", JOB_ID=job, ID=target, JOB_STATUS=status,
                           RESULTS=json.dumps(checks))
    self.assertEqual(result.returncode, 0, result.stderr)

  def render(self, total, failed):
    (self.root / "outputs").write_text("")
    (self.root / "summary").write_text("")
    result = self.run_step("render")
    self.assertEqual(result.returncode, 0, result.stderr)
    outputs = (self.root / "outputs").read_text()
    self.assertIn(f"\ntotal={total}\nfailed={failed}\n", outputs)
    return (self.root / "summary").read_text()

  def test_parallel_jobs_keep_both_artifacts_and_merge_one_row(self):
    self.collect("lint", {"fmt": "success", "validate": "success"})
    self.collect("test", {"test": "success"})
    files = list((self.root / "matrix-report").glob("*.json"))
    self.assertEqual(len(files), 2)
    report = self.render(1, 0)
    self.assertIn("| Directory | fmt | validate | test |", report)
    self.assertIn("| modules/example | ✅ | ✅ | ✅ |", report)
    self.assertEqual(report.count("| modules/example |"), 1)

  def test_test_failure_fails_job_and_report_but_other_target_passes(self):
    self.collect("lint", {"fmt": "success"})
    self.collect("test", {"test": "failure"})
    self.collect("lint", {"fmt": "success"}, target="modules/other")
    self.collect("test", {"test": "success"}, target="modules/other")
    result = self.run_step("fail", RESULTS=json.dumps({"test": "failure"}))
    self.assertEqual(result.returncode, 1)
    self.assertIn("Failed checks: test", result.stdout)
    report = self.render(2, 1)
    self.assertIn("| modules/example | ✅ | ❌ |", report)
    self.assertIn("| modules/other | ✅ | ✅ |", report)

  def test_setup_failure_survives_merging_with_successful_job(self):
    for failed_job in ("lint", "test"):
      with self.subTest(failed_job=failed_job):
        self.collect("lint", {"fmt": "skipped" if failed_job == "lint" else "success"},
                     status="failure" if failed_job == "lint" else "success")
        self.collect("test", {"test": "skipped" if failed_job == "test" else "success"},
                     status="failure" if failed_job == "test" else "success")
        self.assertIn("| ⚠️ modules/example |", self.render(1, 1))

  def test_no_tests_is_skipped_without_failing(self):
    self.collect("lint", {"fmt": "success"})
    self.collect("test", {"test": "skipped"})
    self.assertIn("| modules/example | ✅ | ⏭️ |", self.render(1, 0))

  def test_lint_reports_only_tests_without_a_job(self):
    self.collect("lint", {"fmt": "success", "test": "skipped"})
    self.collect("lint", {"fmt": "success", "test": ""}, target="modules/other")
    self.collect("test", {"test": "failure"}, target="modules/other")
    report = self.render(2, 1)
    self.assertIn("| modules/example | ✅ | ⏭️ |", report)
    self.assertIn("| modules/other | ✅ | ❌ |", report)

  def test_existing_single_job_report_omits_disabled_checks(self):
    self.collect("lint", {"fmt": "success", "docs": ""})
    report = self.render(1, 0)
    self.assertIn("| Directory | fmt |", report)
    self.assertNotIn("docs", report)
    self.assertNotIn("test", report)

  def test_no_artifacts(self):
    self.assertIn("No results were collected.", self.render(0, 0))


if __name__ == "__main__":
  unittest.main()
