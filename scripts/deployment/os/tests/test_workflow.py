"""Keep the only Actions API call read-only and the candidate unpublished."""
from pathlib import Path
import re
import unittest


class WorkflowTests(unittest.TestCase):
    def test_candidate_permissions(self):
        policy = (Path(__file__).resolve().parents[4] / ".github/workflows/os-live.yml").read_text()
        self.assertNotRegex(policy, r":\s*write\b|write-all|pull_request_target")
        self.assertNotIn("actions:", policy.split("\njobs:")[0])
        self.assertRegex(policy, r"(?m)^      actions: read$")
        self.assertEqual(re.findall(r"GH_TOKEN: (.*)", policy), ["${{ github.token }}"])
        self.assertIn("persist-credentials: false", policy)
        self.assertIn("actions/upload-artifact@", policy)
