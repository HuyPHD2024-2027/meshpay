import json

import pytest

from scripts.plot_meshpay_validated_liveness import collect


def test_invalid_realization_cannot_enter_figure(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "scientific_validation.json").write_text(json.dumps({"scientific_eligibility": "INVALID"}))
    with pytest.raises(ValueError, match="scientifically ineligible"):
        collect([run])


def test_invalid_observed_outcome_cannot_enter_figure(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "scientific_validation.json").write_text(json.dumps({
        "claim_eligibility": {"observed_payment_outcomes": "INVALID"}}))
    (run / "scenario_assignment.json").write_text(json.dumps({
        "experiment": "E0", "scenario_id": "e0_compact_static"}))
    with pytest.raises(ValueError, match="observed-outcome ineligible"):
        collect([run], minimum_seeds=1, claim="observed_payment_outcomes")
