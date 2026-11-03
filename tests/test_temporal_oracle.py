from __future__ import annotations

import pytest

from meshpay.benchmark.temporal_oracle import DirectedContact as C, TemporalOracle


def query(oracle, **changes):
    values = dict(created_at=0, deadline=10, request_bytes=100, response_bytes=100,
                  request_ttl_s=10, response_ttl_s=10)
    values.update(changes)
    return oracle.request_response("payer", "authority", **values)


def test_contacts_must_sustain_whole_bundle_in_both_directions():
    assert query(TemporalOracle([C("payer", "authority", 0, 1, 100),
                                 C("authority", "payer", 1, 2, 100)]), deadline=2)
    assert query(TemporalOracle([C("payer", "authority", 0, 0.99, 100),
                                 C("authority", "payer", 1, 2, 100)])) is None


def test_reverse_path_requires_causality_and_deadline():
    assert query(TemporalOracle([C("authority", "payer", 0, 1, 100),
                                 C("payer", "authority", 2, 3, 100)])) is None
    oracle = TemporalOracle([C("payer", "authority", 0, 1, 100), C("authority", "payer", 8, 9, 100)])
    assert query(oracle, deadline=5) is None
    assert query(oracle, deadline=9)[1].arrived_at == 9


def test_store_carry_forward_and_alternative_return_path():
    contacts = [C("payer", "relay", 0, 1, 100), C("relay", "authority", 2, 3, 100),
                C("authority", "bypass", 4, 5, 100), C("bypass", "payer", 6, 7, 100)]
    forward, reverse = query(TemporalOracle(contacts))
    assert forward.arrived_at == 3 and reverse.arrived_at == 7
    assert len(forward.hops) == len(reverse.hops) == 2
    assert query(TemporalOracle(contacts), request_ttl_s=2) is None
    assert query(TemporalOracle(contacts), response_ttl_s=2) is None


def test_duplicate_contact_does_not_inflate_authority_weight():
    contacts = [C("payer", "authority", 0, 1, 100, contact_id="out"),
                C("authority", "payer", 1, 2, 100, contact_id="back")]
    oracle = TemporalOracle(contacts + contacts)
    result = oracle.feasible_weight("payer", {"authority": 7}, created_at=0, deadline=3,
                                    request_bytes=100, response_bytes=100,
                                    request_ttl_s=10, response_ttl_s=10)
    assert result["feasible_weight_units"] == 7
    assert result["evidence_kind"] == "conditional_optimistic_model_bound"
    with pytest.raises(ValueError, match="duplicate"):
        TemporalOracle(contacts + [C("payer", "authority", 4, 5, 100, contact_id="out")])


def test_transport_session_cannot_be_used_as_physical_contact():
    contact = C("payer", "authority", 0, 2, 100, layer="transport")
    with pytest.raises(ValueError, match="layer"):
        TemporalOracle([contact])
    assert TemporalOracle([contact], layer="transport").layer == "transport"


@pytest.mark.parametrize("changes", [{"ended_at": -1}, {"bytes_per_second": 0},
                                     {"started_at": float("nan")}, {"latency_s": -1}])
def test_invalid_contacts_are_rejected(changes):
    values = dict(source="a", destination="b", started_at=0, ended_at=1, bytes_per_second=100)
    values.update(changes)
    with pytest.raises(ValueError):
        C(**values)
