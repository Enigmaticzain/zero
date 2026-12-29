from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vm_acceptance import latest_event, read_events


class VMEvidenceTests(unittest.TestCase):
    def test_reads_only_structured_events_and_uses_latest(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "serial.log"
            log.write_text("kernel noise\n" + json.dumps({"event": "cad_ready", "health": {"step_capable": False}}) +
                           "\n" + json.dumps({"event": "forge_ready", "ok": True}) + "\n",
                           encoding="utf-8")
            events = read_events(log)
            self.assertEqual(len(events), 2)
            self.assertEqual(latest_event(events, "forge_ready")["ok"], True)
            self.assertIsNone(latest_event(events, "missing"))

    def test_missing_log_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(read_events(Path(temporary) / "missing"), [])


if __name__ == "__main__":
    unittest.main()
