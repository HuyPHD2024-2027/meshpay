"""Standalone tests; no dtnd or wireless stack required."""
import base64
import json
import time
import unittest
from unittest.mock import patch

from dtn.dtn7_bridge import Bridge, decode_delivery, daemon_command
from analysis.radio.pure_airtime import extract, reference, union_ns, data_rf_ns


class BridgeTest(unittest.TestCase):
    def bundle(self):
        return dict(bundle_id="b1", src="sta1", dst="auth1", payload={"type":"test"},
                    created_at=time.time(), ttl=60, size_bytes=16, hops=["sta1"])

    def test_delivery_preserves_identity(self):
        b = self.bundle()
        msg = json.dumps(dict(bid="bp7", src="dtn://sta1/", dst="dtn://auth1/incoming",
                              data=base64.b64encode(json.dumps(b).encode()).decode()))
        result = decode_delivery(msg, "auth1")
        self.assertEqual(result["bundle_id"], "b1")
        self.assertEqual(result["payload"], b["payload"])
        self.assertFalse(result["hop_trace_available"])
        with self.assertRaises(ValueError):
            decode_delivery(msg, "auth2")

    def test_idempotent_submission(self):
        bridge = Bridge("sta1", 3000, "/unused")
        b = self.bundle()
        with patch.object(bridge, "request", return_value=b"Sent ADU in bundle bp7 with 10 bytes") as req:
            self.assertTrue(bridge.inject(b)["stored"])
            self.assertTrue(bridge.inject(b)["stored"])
            req.assert_called_once()
            self.assertIn("dst=dtn%3A%2F%2Fauth1%2Fincoming", req.call_args.args[0])

    def test_indeterminate_submission_is_not_replayed(self):
        bridge = Bridge("sta1", 3000, "/unused")
        b = self.bundle()
        with patch.object(bridge, "request", side_effect=TimeoutError) as req:
            self.assertFalse(bridge.inject(b)["stored"])
            self.assertFalse(bridge.inject(b)["stored"])
            req.assert_called_once()

    def test_unsupported_control(self):
        self.assertEqual(Bridge("sta1", 3000, "/unused").control(
            {"type":"relay_policy_update"})["type"], "error")

    def test_daemon_command(self):
        cmd = daemon_command("dtnd", "sta1", "/tmp/sta1", "dtn7-epidemic", 2, 3000)
        self.assertIn("epidemic", cmd)
        self.assertIn("tcp", cmd)
        self.assertIn("mem", cmd)


class AirtimeTest(unittest.TestCase):
    def test_reference(self):
        self.assertEqual(reference()["data_rf_ns"], 616000)
        self.assertEqual(reference()["rf_airtime_ns"], 744000)
        self.assertEqual(reference()["mean_isolated_service_ns"], 1214000)

    def test_union(self):
        self.assertEqual(union_ns([(0, 10), (5, 15), (20, 25)]), 20)

    def test_aggregate_dedup_and_failed_attempt(self):
        header = dict(event="header", schema_version=2, ndbps=1170,
                      preamble_ns=44000, pe_ns=8000, revision="synthetic")
        rf = data_rf_ns(504, 1170)
        a = dict(event="attempt", frame_id=1, aggregate_id=1, stage=0,
                 start_ns=0, rf_end_ns=rf, completion_ns=rf+48000, rf_ns=rf,
                 response_rf_ns=32000, frequency_mhz=5180, psdu_bytes=504,
                 he_su=True, success=True, service_ns=255900)
        b = dict(a, frame_id=2)
        c = dict(a, aggregate_id=3, stage=1, start_ns=500000,
                 rf_end_ns=500000+rf, completion_ns=500000+rf+75000,
                 response_rf_ns=0, success=False)
        rows, result = extract([header, a, b, c,
                                dict(event="shutdown_drain", pending=False)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(result["cumulative_rf_ns"], 2*rf+32000)
        self.assertEqual(result["mac_retry_rf_ns"], rf)
        self.assertEqual(result["duplicate_member_rows"], 1)
        self.assertEqual(result["formula_mismatch_count"], 0)
        self.assertTrue(result["trace_drained"])


if __name__ == "__main__":
    unittest.main()
