import json

import pytest

from meshpay.offline.byzantine_nodes.byzantine_profiles import (
    ActorProfile,
    ActorRole,
    ByzantinePlan,
    SelectionSpec,
    load_byzantine_plan,
    select_actor_names,
    select_weighted_authorities,
)


def test_actor_assignment_is_seeded_disjoint_and_complete():
    candidates = [f"sta{i}" for i in range(1, 7)]
    spec = SelectionSpec(fraction=0.34)
    first = select_actor_names(candidates, spec, 21, "user")
    second = select_actor_names(candidates, spec, 21, "user")
    assert first == second
    assert len(first) == 3
    assert set(first).issubset(candidates)
    assert set(first).isdisjoint(set(candidates) - set(first))


def test_explicit_names_are_exact_and_unknown_names_fail():
    candidates = ["sta1", "sta2", "sta3"]
    assert select_actor_names(candidates, SelectionSpec(names=("sta3", "sta1")), 2, "user") == ("sta3", "sta1")
    with pytest.raises(ValueError, match="unknown user actors"):
        select_actor_names(candidates, SelectionSpec(names=("sta4",)), 2, "user")


def test_weighted_authority_fraction_uses_weight_not_count():
    names = ["auth1", "auth2", "auth3", "auth4"]
    weights = {"auth1": 10, "auth2": 20, "auth3": 30, "auth4": 40}
    selected = select_weighted_authorities(names, weights, SelectionSpec(fraction=0.30), 7)
    assert sum(weights[name] for name in selected) == 30


def test_invalid_and_contradictory_selection_is_rejected():
    with pytest.raises(ValueError, match="only one"):
        SelectionSpec(names=("sta1",), count=1)
    with pytest.raises(ValueError, match="between 0 and 1"):
        SelectionSpec(fraction=1.1)
    with pytest.raises(ValueError, match="only 2 exist"):
        select_actor_names(["sta1", "sta2"], SelectionSpec(count=3), 1, "user")


def test_role_specific_profiles_reject_cross_role_behavior():
    with pytest.raises(ValueError, match="unsupported authority behavior"):
        ActorProfile(ActorRole.AUTHORITY, "double_spend")
    with pytest.raises(ValueError, match="unsupported user behavior"):
        ActorProfile(ActorRole.USER, "equivocate")


def test_plan_resolution_records_user_fraction_and_authority_weight(tmp_path):
    path = tmp_path / "byzantine.json"
    path.write_text(json.dumps({
        "users": {
            "selection": {"count": 1},
            "profile": {"behavior": "replay", "activation": "during_attack"},
        },
        "authorities": {
            "selection": {"names": ["auth2"]},
            "profile": {"behavior": "silent"},
        },
    }), encoding="utf-8")
    plan = load_byzantine_plan(path)
    resolved = plan.resolve(
        ["sta1", "sta2"],
        ["auth1", "auth2", "auth3", "auth4"],
        {"auth1": 25, "auth2": 25, "auth3": 25, "auth4": 25},
        21,
    )
    assert resolved["users"]["count"] == 1
    assert resolved["users"]["fraction"] == 0.5
    assert resolved["authorities"]["byzantine"] == ["auth2"]
    assert resolved["authorities"]["byzantine_weight_fraction"] == 0.25
    assert resolved["behavior_implementation"] == {
        "users": "implemented",
        "authorities": "foundation_only",
    }
    assert resolved["users"]["actors"][resolved["users"]["byzantine"][0]]["seed"] > 0
    assert resolved == plan.resolve(
        ["sta1", "sta2"],
        ["auth1", "auth2", "auth3", "auth4"],
        {"auth1": 25, "auth2": 25, "auth3": 25, "auth4": 25},
        21,
    )


def test_missing_or_invalid_config_fails_before_emulation(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        load_byzantine_plan(tmp_path / "missing.json")
    invalid = tmp_path / "invalid.json"
    invalid.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="root must be"):
        load_byzantine_plan(invalid)


def test_all_honest_default_is_explicit_zero_metadata():
    resolved = ByzantinePlan().resolve(
        ["sta1", "sta2"],
        ["auth1", "auth2"],
        {"auth1": 50, "auth2": 50},
        20,
    )
    assert resolved["users"]["byzantine"] == []
    assert resolved["authorities"]["byzantine"] == []
    assert resolved["authorities"]["byzantine_weight_units"] == 0
