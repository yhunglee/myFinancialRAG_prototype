from finance_bench import cases, verify_gold, assess


def test_gold():
    rows = cases()
    assert len({r["user_input"] for r in rows}) == len(rows) == 60
    assert sum(r["refuse"] for r in rows) == 9
    assert any(r["reference"] == "895902 TWD million" for r in rows)
    verify_gold()


def test_reject_wrong_unit_and_unsupported_refusal():
    row = cases()[0]
    assert not assess(row, row["reference"].replace("million", "billion"), True, False)
    assert not assess(row, row["reference"], False, False)
    refusal = next(r for r in cases() if r["refuse"])
    assert not assess(refusal, "資料不足", False, True)
    assert assess(refusal, "資料不足", False, False)
