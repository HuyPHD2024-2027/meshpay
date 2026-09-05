from scripts.analyze_byzantine_matrix import summarize


def test_seed_level_summary_and_missing_seed_coverage():
    rows = [
        {
            "run_id": "s21", "param.attack": "none", "param.routing": "epidemic",
            "param.byzantine_config": "u25", "param.target_composition": "honest",
            "param.target_role": "both", "param.seed": 21, "run_valid": True,
            "payment_confirmation_rate_percent": 80,
        },
        {
            "run_id": "s22", "param.attack": "none", "param.routing": "epidemic",
            "param.byzantine_config": "u25", "param.target_composition": "honest",
            "param.target_role": "both", "param.seed": 22, "run_valid": True,
            "payment_confirmation_rate_percent": 100,
        },
        {
            "run_id": "bad", "param.attack": "none", "param.routing": "epidemic",
            "param.byzantine_config": "u25", "param.target_composition": "honest",
            "param.target_role": "both", "param.seed": 23, "run_valid": False,
            "payment_confirmation_rate_percent": 0,
        },
    ]
    result = summarize(rows, expected_seeds=[21, 22, 23])
    condition = result["conditions"][0]
    metric = condition["metrics"]["payment_confirmation_rate_percent"]
    assert metric["n"] == 2
    assert metric["mean"] == 90
    assert condition["missing_seeds"] == [23]
    assert result["invalid_rows"] == 1
