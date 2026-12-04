from __future__ import annotations
from meshpay.paths import ROOT

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.contact_budget import ContactBudget, ContactBudgetConfig


def _bundle(number: int) -> Bundle:
    return Bundle.create("auth1", "payer", {"type": "signed", "number": number})


def test_controlled_window_and_joint_budget():
    controller = ContactBudget()
    controller.configure(ContactBudgetConfig("payer", 10, 20, 250, 2))
    a, b, c = (_bundle(i) for i in range(3))
    assert controller.decision(a, "payer", 100, now=9) == "hold_before_contact"
    assert controller.decision(a, "other", 100, now=11) == "pass"
    assert controller.decision(a, "payer", 100, now=11) == "pass"
    assert controller.decision(b, "payer", 100, now=11) == "pass"
    assert controller.decision(c, "payer", 100, now=11) == "deny_budget"
    assert controller.decision(a, "payer", 100, now=12) == "pass"
    assert controller.snapshot()["admitted_wire_bytes"] == 200
    assert controller.decision(c, "payer", 100, now=20) == "deny_after_contact"


def test_byte_budget_and_reconfiguration():
    controller = ContactBudget()
    controller.configure(ContactBudgetConfig("payer", 0, 10, 150, 3))
    assert controller.decision(_bundle(1), "payer", 100, now=1) == "pass"
    assert controller.decision(_bundle(2), "payer", 100, now=1) == "deny_budget"
    controller.configure(ContactBudgetConfig("payer", 2, 12, 200, 2))
    assert controller.snapshot()["admitted_wire_bytes"] == 0
