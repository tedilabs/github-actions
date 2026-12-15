import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


GITHUB = Path(__file__).resolve().parents[3]


class TerraformResolveTargets(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.root = Path(temporary.name)

  def touch(self, name):
    path = self.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()

  def check_matrix(self, kind, targets, expected, directory="tests", enabled=True):
    workflow = GITHUB / f"workflows/terraform.{kind}.integration.yaml"
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    step = next(s for s in jobs["changed"]["steps"] if s.get("id") == "resolve-targets")
    self.assertIn("terraform.resolve-targets@", step["uses"])
    action = GITHUB / "actions/terraform.resolve-targets/action.yaml"
    script = yaml.safe_load(action.read_text())["runs"]["steps"][0]["run"]
    output = self.root / "outputs"
    output.write_text("")
    result = subprocess.run(
      ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
      cwd=self.root, text=True, capture_output=True,
      env={**os.environ, "GITHUB_OUTPUT": str(output), "TARGETS": json.dumps(targets),
           "TEST_DIRECTORY": directory, "TEST_ENABLED": json.dumps(enabled)},
    )
    self.assertEqual(result.returncode, 0, result.stderr)
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    rows = [{"path": t} if kind == "modules" else t for t in targets]
    self.assertEqual(json.loads(values["lint_targets"]),
                     [dict(row, has_tests=row in expected) for row in rows])
    self.assertEqual(json.loads(values["test_targets"]), expected)
    self.assertEqual(json.loads(values["has_tests"]), bool(expected))
    self.assertIn("needs.changed.outputs.has_tests", jobs["test"]["if"])
    for job in ("lint", "test"):
      self.assertIn(f"needs.changed.outputs.{job}_targets",
                    jobs[job]["strategy"]["matrix"]["include"])

  def test_report_survives_a_skipped_test_job(self):
    for kind in ("modules", "workspaces"):
      workflow = GITHUB / f"workflows/terraform.{kind}.integration.yaml"
      jobs = yaml.safe_load(workflow.read_text())["jobs"]
      collect = next(s for s in jobs["lint"]["steps"] if s.get("id") == "results")
      self.assertIn("inputs.test_enabled && !matrix.has_tests && 'skipped' || ''",
                    json.loads(collect["with"]["results"])["test"])
      self.assertIn("always()", jobs["report"]["if"])
      self.assertNotIn("has_tests", jobs["report"]["if"])

  def test_mixed_modules(self):
    self.touch("with spaces/tests/main.tftest.hcl")
    self.touch("root/main.tftest.json")
    self.touch("nested/tests/sub/ignored.tftest.hcl")
    self.touch("empty/main.tf")
    self.check_matrix("modules", ["empty", "with spaces", "nested", "root"],
                      [{"path": "with spaces"}, {"path": "root"}])

  def test_custom_directory_and_project_workspaces(self):
    self.touch("app/qa suite/check.tftest.json")
    self.touch("other/tests/default.tftest.hcl")
    self.touch("other/dev/ignored.tftest.hcl")
    self.touch("single/main.tftest.hcl")
    rows = [{"project": "app", "workspace": "dev"},
            {"project": "app", "workspace": "prod"},
            {"project": "other", "workspace": "dev"},
            {"project": "single", "workspace": ""}]
    self.check_matrix("workspaces", rows, [rows[0], rows[1], rows[3]], "qa suite")

  def test_empty_no_tests_and_disabled(self):
    for kind, target in (("modules", "example"),
                         ("workspaces", {"project": "example", "workspace": ""})):
      with self.subTest(kind=kind):
        self.check_matrix(kind, [], [])
        self.touch("example/main.tf")
        self.check_matrix(kind, [target], [])
        self.touch("example/main.tftest.hcl")
        self.check_matrix(kind, [target], [], enabled=False)
        (self.root / "example/main.tftest.hcl").unlink()


if __name__ == "__main__":
  unittest.main()
