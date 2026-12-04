"""Radio extraction arithmetic and synthetic trace tests."""
import unittest
from meshpay.analysis.radio.pure_airtime import extract, reference, union_ns, data_rf_ns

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
