"""Offline coverage only. No privileges or emulator needed."""
import json
import platform
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from meshpay.experiments.mobility import icdcs_load as load


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entries = list(load.plan(self.root))
        self.out = self.root / "results/icdcs27/load-v1"
        self.out.mkdir(parents=True)
        _, self.pilot, self.spec = next(x for x in self.entries if x[0])
        self.pilot.mkdir()
        load.write_json(self.pilot / "manifest.json", dict(self.spec, revision=load.PILOT,
                        host=platform.node()))

    def test_grid(self):
        self.assertEqual(len(self.entries), 18)
        self.assertEqual(len({dest for _, dest, _ in self.entries}), 18)
        self.assertEqual([(s["rate"], s["seed"]) for r, _, s in self.entries if r], [(2, 30)])
        for _, _, s in self.entries:
            self.assertEqual(s["expected"], 120 * s["rate"])
            self.assertEqual(s["command"][-2:], ["--attack", "none"])
            self.assertIn(s["seed"], (30, 31, 32))
            self.assertFalse(s["validators"] or s["relays"])

    def test_mismatch(self):
        with self.assertRaises(SystemExit):
            load.verify_manifest(self.pilot, dict(self.spec, seed=31), load.PILOT)

    @patch.object(load, "check_sources", return_value="test")
    @patch.object(load.subprocess, "run")
    @patch.object(load, "summarize")
    def test_resume(self, summarize, run, sources):
        summarize.side_effect = lambda dest, s, reuse: dict(rate=s["rate"], seed=s["seed"], p60=.75)
        with patch.object(load.shutil, "disk_usage") as disk:
            disk.return_value.free = load.MIN_FREE + 1
            load.execute(self.out, self.entries, False)
            self.assertEqual(run.call_count, 17)
            self.assertEqual(len(json.loads((self.out / "summary.json").read_text())), 18)
            load.execute(self.out, self.entries, True)
            self.assertEqual(run.call_count, 17)
            self.assertFalse((self.pilot / "completed.json").exists())
            (self.entries[0][1] / "completed.json").unlink()
            with self.assertRaises(SystemExit):
                load.execute(self.out, self.entries, True)
            self.assertEqual(run.call_count, 17)

    @patch.object(load, "check_sources", return_value="test")
    @patch.object(load.subprocess, "run")
    @patch.object(load, "summarize", return_value=dict(rate=2, seed=30, p60=.8))
    def test_disk(self, summarize, run, sources):
        with patch.object(load.shutil, "disk_usage") as disk:
            disk.return_value.free = 1
            with self.assertRaises(SystemExit):
                load.execute(self.out, self.entries, False)
        run.assert_not_called()

    def test_distinct_recipients(self):
        (self.root / "traces").mkdir()
        (self.root / "benchmark.json").write_text('{"timing":{"started_at":100}}')
        rows = [dict(order_id=oid, created_s=0, deadlines={60: dict(success=False)}, host="sta1")
                for oid in ("a", "b")]
        events = [dict(order_id=oid, node=f"auth{i}", event="transfer_order_delivered_to_authority",
                       time=161 if oid == "a" and i == 6 else 160)
                  for oid in ("a","b") for i in [1,2,3,4,5,5,6]]
        (self.root / "traces/payments.jsonl").write_text("\n".join(map(json.dumps, events)))
        counts = load.breakdown(self.root, rows)["sta1"]
        self.assertEqual(counts["fewer_than_six_recipients"], 1)
        self.assertEqual(counts["other_misses"], 1)
