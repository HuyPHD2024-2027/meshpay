import gzip
import json
import runpy
import tempfile
import unittest
from pathlib import Path

from meshpay.experiments.benchmark.actor_clock import actor_clock, phase_at
from meshpay.experiments.mobility.icdcs2027 import CLIENTS, VALIDATORS, cases, case, manifest
from meshpay.experiments.mobility.icdcs_audit import audit, cohort, first_votes, recovery

# The package initializer imports Mininet stations. Exercise the real standalone
# profile parser without importing or mocking the wireless runtime.
load_byzantine_plan = runpy.run_path(str(Path(__file__).resolve().parents[1] /
    "meshpay/payments/byzantine_nodes/byzantine_profiles.py"))["load_byzantine_plan"]


class StudyTests(unittest.TestCase):
    def test_onset_restoration(self):
        clock = actor_clock("none", "during_attack", 120, 120, 420)
        self.assertEqual([phase_at(clock, t, 120, 120) for t in (119, 120, 239, 240)],
                         ["pre_attack", "during_attack", "during_attack", "post_attack"])
        self.assertEqual(actor_clock("none", "always", 0, 0, 120), "none")
        with self.assertRaises(ValueError):
            actor_clock("none", "during_attack", 120, 120, 180)

    def test_matrix(self):
        prior = {str(seed): CLIENTS for seed in range(20, 30)}
        self.assertEqual(len(list(cases("pilot"))), 18)
        with tempfile.TemporaryDirectory() as tmp:
            for suite, n in [("honest", 190), ("persistent", 200), ("transient", 50), ("prior", 40)]:
                rows = list(cases(suite, 2, prior))
                self.assertEqual(len(rows), n)
                for i, spec in enumerate(rows):
                    cmd = manifest(Path(tmp), i, spec)["command"]
                    self.assertEqual("--relay-through-settle" in cmd,
                                     bool(spec["relays"]) and not spec["timed"])
                    if spec["validators"]:
                        plan = load_byzantine_plan(cmd[cmd.index("--byzantine-config")+1])
                        self.assertEqual(list(plan.authority_selection.names), spec["validators"])
                        self.assertEqual(plan.authority_profile.activation.value,
                                         "during_attack" if spec["timed"] else "always")
        self.assertEqual(case(20, 2, k=8)["relays"][:2], case(20, 2, k=2)["relays"])
        with self.assertRaises(ValueError):
            list(cases("prior", 2))

    def test_recovery(self):
        control = [10] * 48
        control[24] = 0
        self.assertEqual(recovery([9] * 48, control), 10)
        self.assertIsNone(recovery([0] * 40 + [10] * 8, control))
        self.assertEqual([cohort(t) for t in [60, 61, 120, 181, 240]],
                         ["before", "crossing", "during", "crossing", "after"])

    def test_duplicates(self):
        vote = dict(event="signed_transfer_order_delivered_to_collector", order_id="a",
                    signature_valid=True, epoch=1, matches_created_order=True,
                    authority="auth1", accepted_by_collector=True, time=10)
        self.assertEqual(first_votes([vote, dict(vote, time=9), dict(vote, signature_valid=False,
                          authority="auth2")], 1), {"a": {"auth1": 9}})

    def test_zero_exposure_conflict_censoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "traces").mkdir()
            spec = dict(case(20, 2, k=1), expected=1)
            node = spec["relays"][0]
            with gzip.open(root / f"traces/router-{node}.jsonl.gz", "wt") as f:
                f.write("")
            (root / "traces/payments.jsonl").write_text("")
            actors = dict(epoch=1, byzantine=[], weights=dict.fromkeys(VALIDATORS, 1))
            (root / "byzantine_metadata.json").write_text(json.dumps(dict(authorities=actors)))
            (root / "byzantine_safety.json").write_text('{"conflicting_certificates": 1}')
            events = [dict(event="relay_policy_applied", node=node, policy="drop_all",
                           active=active, time=t) for active, t in [(True, 0), (False, 182)]]
            events.append(dict(event="payment_created", order_id="x", time=120, sender_host=node))
            (root / "payment.log").write_text("\n".join(map(json.dumps, events)))
            for end in [181, 170]:
                timing = dict(started_at=1, traffic_ended_at=121, ended_at=end)
                (root / "benchmark.json").write_text(json.dumps(dict(timing=timing)))
                result = audit(root, spec)
                self.assertEqual(result["safety"]["conflicting_certificates"], 1)
                self.assertEqual(result["zero_exposure"], [node])
                self.assertEqual(result["certified_tps"], 0 if end == 181 else None)
                self.assertEqual(result["requests"][0]["deadlines"][60] is None, end == 170)
