import copy

import pytest

from RAGAS_folder.calibration import build, compare, load_review


def batch():
    cases = {str(i): (str(i % 2), {"response": str(i)}, {"faithfulness": 0})
             for i in range(6)}
    return build(cases, 2, 21)


def test_blind_balanced_repeatable():
    form, key = batch()
    assert form == batch()[0]
    assert sorted(x[0] for x in key.values()) == ["0", "0", "1", "1"]
    assert len(form["items"]) == 4
    for item in form["items"]:
        assert set(item) == {"code", "response", "human", "note"}
        assert all(v is None for v in item["human"].values())
    with pytest.raises(ValueError):
        build({"x": ("a", {}, {})}, 0, 21)


def test_partial_pairs_zero_and_missing():
    form, key = batch()
    review = copy.deepcopy(form)
    assert compare(form, key, review)["metrics"]["faithfulness"]["mae"] is None
    review["reviewer"] = "unit-test"
    review["items"].reverse()
    review["items"][0]["human"].update(faithfulness=0, context_recall=1)
    review["items"][1]["human"]["faithfulness"] = 1
    metrics = compare(form, key, review)["metrics"]
    assert metrics["faithfulness"] == dict(paired=2, missing_human=2, missing_judge=0,
                                          mae=0.5, judge_minus_human=-0.5)
    assert metrics["context_recall"]["missing_judge"] == 4
    assert metrics["context_recall"]["paired"] == 0


@pytest.mark.parametrize("value", [-1, 1.1, True, "1", float("nan"), float("inf")])
def test_invalid_score(value):
    form, key = batch()
    review = copy.deepcopy(form)
    review["reviewer"] = "unit-test"
    review["items"][0]["human"]["faithfulness"] = value
    with pytest.raises(ValueError):
        compare(form, key, review)


@pytest.mark.parametrize("change", [lambda a: a.pop(), lambda a: a.append(a[0]),
    lambda a: a[0].update(code="unknown"), lambda a: a[0].update(response="edited"),
    lambda a: a[0]["human"].update(other=1), lambda a: a[0]["human"].update(faithfulness=0)])
def test_invalid_form_or_unsigned_score(change):
    form, key = batch()
    review = copy.deepcopy(form)
    change(review["items"])
    with pytest.raises(ValueError):
        compare(form, key, review)


def test_duplicate_json_field():
    with pytest.raises(ValueError):
        load_review('{"reviewer":"x","reviewer":"y"}')
