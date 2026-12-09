from research.w25.bridge_factors import comparison_design, factorial_interaction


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


def test_factorial_arms_hold_other_environment_signals_and_offers_fixed():
    before = {"environment": {"certificate_verified": 0.6, "information_asymmetry": 0.25,
                              "fixed": 0.1}, "offer": {"price": 1}, "observations": []}
    after = {"environment": {"certificate_verified": 0.2, "information_asymmetry": 0.55,
                             "fixed": 0.9}, "offer": {"price": 2}, "observations": [{"excluded": True}]}
    cells, contrasts = comparison_design(before, after, "factorial")
    for level, source in (("original", before), ("followup", after)):
        prefix = f"{level}_offer"
        arms = {
            f"{prefix}_control": (0.6, 0.25),
            f"{prefix}/certificate_verified": (0.2, 0.25),
            f"{prefix}/information_asymmetry": (0.6, 0.55),
            f"{prefix}/both_signals": (0.2, 0.55),
        }
        for arm, (certificate, asymmetry) in arms.items():
            assert cells[arm] == ({"certificate_verified": certificate,
                                   "information_asymmetry": asymmetry, "fixed": 0.1},
                                  source["offer"], [])
        assert contrasts[f"{prefix}/both_signals"] == (f"{prefix}_control", f"{prefix}/both_signals")


def test_factorial_interaction_detects_joint_only_increment():
    arms = {
        "neither": {"trust": 2, "accept": 4, "roundoff": 0.1},
        "certificate_verified": {"trust": 4, "accept": 5, "roundoff": 0.2},
        "information_asymmetry": {"trust": 5, "accept": 6, "roundoff": 0.2},
        "both": {"trust": 7, "accept": 10, "roundoff": 0.3},
    }
    assert factorial_interaction(arms) == {"trust": 0, "accept": 3, "roundoff": 0}
