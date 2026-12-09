from research.w25.bridge_memory import reports, trajectory


def test_reports_preserve_distinct_event_channels():
    expected = {"promise": (True, False), "defect": (False, True),
                "both": (True, True), "clean": (False, False)}
    for event, (promise, defect) in expected.items():
        assert reports(["p2", "p1"], event) == [
            {"persona_id": pid, "promise_broken": promise, "defect_observed": defect}
            for pid in ("p2", "p1")
        ]
    assert reports([], "both") == []


def test_trajectory_passes_updated_state_and_replays_every_round():
    calls = []

    def step(cohort, lag, observations):
        calls.append((cohort, lag, observations))
        return {"cohort": lag}

    event = reports(["p1"], "both")
    clean = reports(["p1"], "clean")
    assert trajectory(step, {"cohort": 0}, event, clean) == {
        1: {"cohort": 1}, 2: {"cohort": 2}, 4: {"cohort": 4},
    }
    assert calls == [(0, 1, event), (1, 2, clean), (2, 3, clean), (3, 4, clean)]
