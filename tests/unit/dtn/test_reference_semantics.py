"""Regression tests for the existing Python DTN, not a DTN7 integration."""
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.routing.epidemic import EpidemicRouter
from meshpay.dtn.store import BundleStore


class ReferenceSemanticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_oversized_bundle_does_not_evict(self):
        store = BundleStore(self.root, max_bundles=2, max_bytes=100)
        small = Bundle.create("a", "z", {"x": "y"})
        large = Bundle.create("a", "z", {"x": "y"*200})
        self.assertTrue(store.save(small))
        self.assertFalse(store.save(large))
        self.assertEqual(store.ids(), {small.bundle_id})

    def test_inventory_after_eviction(self):
        a = EpidemicRouter("a", self.root / "a")
        b = EpidemicRouter("b", self.root / "b", max_store_bundles=1)
        item = Bundle.create("a", "c", {"x": 1})
        a.store.save(item)
        b.store.save(item)
        a._observe_peer_inventory("b", b._summary_message("a", *b.store.snapshot()))
        version, ids = b.store.retained_receipt([item.bundle_id])
        a._remember_peer_has("b", ids, {"epoch": b._router_epoch, "inventory_version": version})
        self.assertEqual(a.select_bundles_for_peer(a._peer_known_ids["b"], "b"), [])
        b.store.save(Bundle.create("b", "c", {"x": 2}))
        known = a._observe_peer_inventory("b", b._summary_message("a", *b.store.snapshot()))
        self.assertEqual(a.select_bundles_for_peer(known, "b"), [item])

    def test_delayed_receipt_cannot_restore_evicted_history(self):
        r = EpidemicRouter("a", self.root)
        bundle = Bundle.create("a", "c", {"x": 1})
        r.store.save(bundle)
        r._observe_peer_inventory("b", {"epoch": "e", "inventory_version": 2, "ids": []})
        r._remember_peer_has("b", [bundle.bundle_id], {"epoch": "e", "inventory_version": 1})
        self.assertNotIn(bundle.bundle_id, r._peer_known_ids["b"])

    def test_receipt_only_retained_ids(self):
        r = EpidemicRouter("b", self.root / "b", max_store_bundles=1)
        x = Bundle.create("a", "c", {"x": 1})
        y = Bundle.create("a", "c", {"x": 2})
        r.store.save(x)
        r.store.save(y)
        ids, _ = r._retained_batch_receipt({"bundles": [x.to_dict(), y.to_dict()]})
        self.assertEqual(ids, [y.bundle_id])

    def test_confirmation_does_not_prune_other_bundles(self):
        store = BundleStore(self.root)
        request = Bundle.create("a", "c", {"type": "transfer_order", "data": {"order_id":"1"}})
        confirmation = Bundle.create("b", "c", {"type": "confirmation_order", "data": {"order_id":"1"}})
        store.save(request)
        store.save(confirmation)
        self.assertEqual(store.ids(), {request.bundle_id, confirmation.bundle_id})

    def test_opt_in_vaccine_prunes_and_rejects_reinsertion(self):
        with patch.dict("os.environ", {"MESHPAY_DTN_LEGACY_VACCINE_PRUNING": "1"}):
            store = BundleStore(self.root)
        request = Bundle.create("a", "c", {"type": "transfer_order", "data": {"order_id": "1"}})
        vote = Bundle.create("c", "a", {"type": "signed_transfer_order", "data": {"order_id": "1"}})
        unrelated = Bundle.create("a", "c", {"type": "transfer_order", "data": {"order_id": "2"}})
        confirmation = Bundle.create("a", "c", {"type": "confirmation_order", "data": {"order_id": "1"}})
        for bundle in (request, vote, unrelated):
            self.assertTrue(store.save(bundle))
        generation = store.remove_version
        self.assertTrue(store.save(confirmation))
        self.assertEqual(store.ids(), {confirmation.bundle_id, unrelated.bundle_id})
        self.assertEqual(store.remove_version, generation + 2)
        self.assertFalse(store.save(request))
        self.assertFalse(store.save(vote))
        self.assertEqual(store.diagnostics["confirmation_prunes"], 2)
        self.assertEqual(store.diagnostics["superseded_drops"], 2)
        _, retained = store.retained_receipt([request.bundle_id, confirmation.bundle_id])
        self.assertEqual(retained, [confirmation.bundle_id])

    def test_duplicate_admission_is_atomic(self):
        store = BundleStore(self.root)
        bundle = Bundle.create("a", "b", {"x": 1})
        self.assertTrue(store.save(bundle))
        self.assertFalse(store.save(bundle))
        self.assertEqual(store.diagnostics["bundles_saved"], 1)

    def test_trusted_superseded_receipt_is_not_custody(self):
        with patch.dict("os.environ", {"MESHPAY_DTN_LEGACY_VACCINE_PRUNING": "1"}):
            a = EpidemicRouter("a", self.root / "a")
            b = EpidemicRouter("b", self.root / "b")
        item = Bundle.create("a", "c", {"type": "transfer_order", "data": {"order_id": "1"}})
        confirmation = Bundle.create("a", "b", {"type": "confirmation_order", "data": {"order_id": "1"}})
        a.store.save(item)
        b.store.save(confirmation)
        self.assertFalse(b.store.save(item))
        a._observe_peer_inventory("b", b._summary_message("a", *b.store.snapshot()))
        retained, receipt = b._retained_batch_receipt({"bundles": [item.to_dict()]})
        self.assertEqual(retained, [])
        self.assertEqual(receipt["superseded_ids"], [item.bundle_id])
        a._remember_peer_superseded("b", {item.bundle_id}, receipt)
        known = a._observe_peer_inventory("b", b._summary_message("a", *b.store.snapshot()))
        self.assertIn(item.bundle_id, known)
        self.assertTrue(a.store.has(item.bundle_id))
        a._observe_peer_inventory("b", {"epoch": "restart", "inventory_version": 0, "ids": [], "summary_complete": True})
        self.assertNotIn(item.bundle_id, a._peer_superseded_ids.get("b", set()))

    def test_final_destination_not_relayed(self):
        r = EpidemicRouter("b", self.root)
        item = Bundle.create("a", "b", {"x": 1})
        r.store.save(item)
        self.assertEqual(r.select_bundles_for_peer(set(), "c"), [])

    def test_summary_advertises_exact_inventory(self):
        r = EpidemicRouter("a", self.root)
        for i in range(5):
            r.store.save(Bundle.create("a", "c", {"x": i}))
        summary = r._summary_message("b", *r.store.snapshot())
        self.assertEqual(summary["ids"], sorted(r.store.ids()))
        self.assertTrue(summary["summary_complete"])
        self.assertEqual(summary["store_count"], 5)

    def test_first_encounter_suppresses_shared_inventory(self):
        a = EpidemicRouter("a", self.root / "a")
        b = EpidemicRouter("b", self.root / "b")
        for i in range(128):
            bundle = Bundle.create("a", "c", {"x": i})
            a.store.save(bundle)
            b.store.save(bundle)
        known = a._observe_peer_inventory("b", b._summary_message("a", *b.store.snapshot()))
        self.assertEqual(len(known), 128)
        self.assertEqual(a.select_bundles_for_peer(known, "b"), [])
        missing = Bundle.create("a", "c", {"x": 128})
        a.store.save(missing)
        self.assertEqual(a.select_bundles_for_peer(known, "b"), [missing])


if __name__ == "__main__":
    unittest.main()
