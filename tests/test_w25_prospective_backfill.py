from research.w25.prospective_backfill import retained_cases
from research.w25.prospective_outages import CHANGE_STEP
from research.w25.prospective_sequential import forecast, generate


def test_batch_uses_event_order_and_never_arrives_early():
    cases = generate("abrupt_reversal", 3, change_step=CHANGE_STEP)
    by_step = {case.step: case for case in cases}
    permanent = retained_cases(cases, 32, 56, "permanent")
    batch = retained_cases(cases, 32, 56, "batch")
    assert [case.step for case in batch] == [case.step for case in cases]
    assert {case.released_at(4) for case in batch if 32 <= case.step < 56} == {60}
    assert forecast(permanent, by_step[59], "rolling", 4) == forecast(batch, by_step[59], "rolling", 4)
    assert forecast(batch, by_step[60], "rolling", 4)["evidence_steps"] == list(range(32, 56))
