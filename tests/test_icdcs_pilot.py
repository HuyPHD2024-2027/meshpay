"""Offline tests for the single-run pilot. Never invoke Mininet."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshpay.experiments.mobility import icdcs_pilot as pilot


class PilotTests(unittest.TestCase):
    def test_preview(self):
        text = subprocess.check_output([sys.executable, "-m", pilot.__name__], text=True)
        for option in ("--clients 16", "--authorities 8", "--attack none", "--seed 30",
                       "--payment-rate 2", "--duration 120", "--settle-time 60",
                       "--warmup 5", "--routing epidemic", "--no-clean", "pilot-2-seed30"):
            self.assertIn(option, text)
        self.assertNotIn("--byzantine-config", text)

    def test_refuse_existing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "results/icdcs27/pilot-2-seed30"
            path.mkdir(parents=True)
            with patch.object(pilot, "__file__", str(Path(temp) / "a/b/c/pilot.py")), \
                    patch.object(sys, "argv", ["pilot", "--run"]), \
                    patch.object(pilot.os, "geteuid", return_value=0), \
                    patch.dict(pilot.os.environ, WMEDIUMD_DIR=temp), \
                    patch.object(pilot.subprocess, "run") as run:
                with self.assertRaises(SystemExit):
                    pilot.main()
                run.assert_not_called()

    def test_review(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "traces").mkdir()
            (folder / "traces/payments.jsonl").write_text(
                '{"event":"transfer_order_delivered_to_authority","order_id":"x"}')
            (folder / "payment.log").write_text(
                '{"event":"payment_submission_finished","submitted":240}')
            config = dict(clients=16, authorities=8, attack="none", byzantine_config=None,
                          routing="epidemic", medium="adhoc", payment_rate=2, seed=30,
                          duration=120, settle_time=60, warmup=5, no_mobility=False,
                          min_velocity=.5, max_velocity=2, node_range=30, area_width=200,
                          area_height=160, max_store_bundles=0, max_bundles_per_exchange=64)
            (folder / "benchmark_config.json").write_text(json.dumps(config))
            row = dict(order_id="x", replies_s={"auth1": 1}, deadlines={60: dict(success=True)},
                       accepted=False, created_s=1)
            for growth in [True, False]:
                lines = [dict(node="sta1", rx_bytes=v, tx_bytes=v) for v in [0, int(growth)]]
                (folder / "network_raw.jsonl").write_text("\n".join(map(json.dumps, lines)))
                report = dict(issues=[], requests=[row], eligible_honest_control=True,
                              certifications_per_10s=[1]+[0]*17, safety={})
                with patch.object(pilot, "audit", return_value=report):
                    check = pilot.review(folder, pilot.case(30, 2))
                self.assertEqual(bool(check["issues"]), not growth)
                self.assertEqual(check["deadline_hits"], 1)
                self.assertEqual(check["accepted"], 0)

    def test_run_records_one_command_without_starting_mininet(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "results/icdcs27/pilot-2-seed30"
            with patch.object(pilot, "__file__", str(Path(temp) / "a/b/c/pilot.py")), \
                    patch.object(sys, "argv", ["pilot", "--run"]), \
                    patch.object(pilot.os, "geteuid", return_value=0), \
                    patch.dict(pilot.os.environ, WMEDIUMD_DIR=temp), \
                    patch.object(pilot.subprocess, "check_output", side_effect=["abc123", ""]), \
                    patch.object(pilot.subprocess, "run") as run, \
                    patch.object(pilot, "review", return_value={"issues": []}):
                pilot.main()
                run.assert_called_once()
                manifest = json.loads((path / "manifest.json").read_text())
                self.assertEqual(run.call_args.args[0], manifest["command"])
                self.assertEqual(manifest["expected"], 240)
                self.assertEqual(manifest["revision"], "abc123")
                self.assertEqual(json.loads((path / "review.json").read_text()), {"issues": []})
