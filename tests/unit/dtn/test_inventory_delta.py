import pytest
from meshpay.dtn.inventory_delta import InventoryCodec, MODE


def summary(ids, epoch="e"):
    return {"node": "a", "epoch": epoch, "inventory_version": 1,
            "inventory_mode": "exact_inventory_v1", "summary_complete": True,
            "store_count": len(ids), "ids": sorted(ids)}


def test_delta_roundtrip(monkeypatch):
    monkeypatch.setenv("MESHPAY_DTN_INCREMENTAL_INVENTORY", "1")
    a, b = InventoryCodec(), InventoryCodec()
    ids = {f"bundle-{i:04d}" for i in range(100)}
    first = a.encode(summary(ids))
    assert first["inventory_mode"] != MODE
    b.decode(first)
    a.decode(b.encode(summary(ids)))
    changed = (ids - {"bundle-0000"}) | {"new"}
    delta = a.encode(summary(changed))
    assert delta["inventory_mode"] == MODE
    assert b.decode(delta)["ids"] == sorted(changed)
    assert a.encode(summary(changed, epoch="new"))["inventory_mode"] != MODE


def test_bad_base_and_reconnect(monkeypatch):
    monkeypatch.setenv("MESHPAY_DTN_INCREMENTAL_INVENTORY", "1")
    a, b = InventoryCodec(), InventoryCodec()
    ids = {f"bundle-{i:04d}" for i in range(100)}
    b.decode(a.encode(summary(ids)))
    a.decode(b.encode(summary(ids)))
    delta = a.encode(summary(ids))
    assert delta["inventory_mode"] == MODE
    with pytest.raises(ConnectionError):
        InventoryCodec().decode(delta)
    with pytest.raises(ConnectionError):
        b.decode(dict(delta, inventory_digest="corrupt"))
    assert InventoryCodec().encode(summary(ids))["inventory_mode"] != MODE


def test_disabled_and_legacy_peer(monkeypatch):
    monkeypatch.setenv("MESHPAY_DTN_INCREMENTAL_INVENTORY", "0")
    original = summary({"x"})
    assert InventoryCodec().encode(original) == original
    monkeypatch.setenv("MESHPAY_DTN_INCREMENTAL_INVENTORY", "1")
    a = InventoryCodec()
    a.encode(original)
    a.decode(original)
    assert a.encode(original)["inventory_mode"] != MODE
