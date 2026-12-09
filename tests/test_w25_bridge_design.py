from research.w25.bridge_factors import comparison_design


def test_single_signal_controls_change_only_one_field_at_each_offer_level():
    before = {"environment": {"pressure": 0.2, "trust": 0.4, "fixed": 0.1},
              "offer": {"price": 1}, "observations": []}
    after = {"environment": {"pressure": 0.9, "trust": 0.1, "fixed": 0.1},
             "offer": {"price": 2}, "observations": [{"defect_observed": True}]}

    cells, contrasts = comparison_design(before, after, "single-signal")

    assert set(contrasts) == {
        "placebo", "original_offer/pressure", "original_offer/trust",
        "followup_offer/pressure", "followup_offer/trust",
    }
    assert cells["base"] == cells["placebo"]
    for name in contrasts.keys() - {"placebo"}:
        control, treatment = contrasts[name]
        environment, offer, observations = cells[treatment]
        control_environment, control_offer, control_observations = cells[control]
        signal = name.split("/")[1]
        assert offer == control_offer
        assert observations == control_observations == []
        assert environment == {**control_environment, signal: after["environment"][signal]}
