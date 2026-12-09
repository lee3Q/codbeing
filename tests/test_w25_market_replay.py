from research.w25.market_replay import analyze


def settle(seq, amount, sku="fictional", grade="A"):
    return {"seq": seq, "kind": "settle", "data": {"sku": sku, "grade": grade, "amount": amount}}


def test_duplicate_conflict_missing_and_invalid_rows_are_reported():
    first = settle(1, 5)
    rows = [first, first, settle(2, 5), settle(2, 7), settle(3, 1, sku="missing"),
            settle(4, float("inf")), {"kind": "other"}, settle(5, True)]
    report = analyze({"settlements": rows}, {"fictional": {"kind": "food", "list_price": 10}})
    assert report["settlement_weighted"] == {"n": 1, "median": 0.5}
    assert report["excluded_rows"] == {
        "duplicate_sequence": 2, "conflicting_sequence": 1, "missing_catalog_entry": 1,
        "invalid_price": 2, "not_settlement": 1,
    }
    assert "fictional" not in repr(report)


def test_sku_reweighting_and_within_sku_contrast():
    rows = [settle(index, 9) for index in range(1, 5)]
    rows += [settle(5, 7, grade="B"), settle(6, 3, sku="other")]
    report = analyze({"settlements": rows}, {
        "fictional": {"kind": "food", "list_price": 10},
        "other": {"kind": "goods", "list_price": 10},
    })
    assert report["settlement_weighted"] == {"n": 6, "median": 0.9}
    assert report["sku_weighted"] == {"n": 2, "median": 0.6}
    assert report["within_sku_grade_delta"]["A-B"]["positive"] == 1
