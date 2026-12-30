"""Run offline: python -B -m pytest -p no:cacheprovider tests/test_gold_suite.py."""
import json
from collections import Counter
from decimal import Decimal

import pytest

import gold_suite as g


@pytest.fixture(scope="module")
def suite():
    if not g.DB.exists() or not g.RAW.exists():
        pytest.skip("本機未提供原始財報或市場快照")
    return g.build()


def test_snapshot(suite):
    assert Counter(x["category"] for x in suite) == dict.fromkeys(g.GROUPS, 50)
    assert len({x["id"] for x in suite}) == len({x["question"] for x in suite}) == 300
    if g.OUTPUT.exists():
        assert suite == json.loads(g.OUTPUT.read_text(encoding="utf-8"))


def test_schema(suite):
    schema = pytest.importorskip("jsonschema")
    schema.Draft202012Validator.check_schema(g.SCHEMA)
    schema.Draft202012Validator(g.SCHEMA).validate(suite)


def test_recompute(suite):
    for row in suite:
        gold = row["expected"]
        if gold["kind"] != "numeric":
            continue
        values = [Decimal(str(x["value"])) for x in gold["operands"]]
        a, b = values[0], values[-1]
        op = gold["operation"]
        result = {"value": a, "difference": a-b, "sum": sum(values),
                  "growth_pct": 100*(a/b-1), "ratio_pct": 100*a/b,
                  "inverse_pct": 100/a}[op]
        assert abs(result - Decimal(str(gold["value"]))) <= Decimal(str(gold["abs_tol"]))
        for x in gold["operands"]:
            assert x["ticker"] in row["tickers"] and x["period"] in row["periods"]
            assert str(x["value"]) in row["evidence"][x["evidence_index"]]["quote"].replace(",", "")


def test_scopes(suite):
    for row in suite:
        assert row["refuse"] == (row["expected"]["kind"] == "refusal")
        if row["as_of"] is None:
            assert row["tool"] == "transcript" and all(e["available_at"] is None for e in row["evidence"])
        else:
            assert all(e["available_at"] <= row["as_of"] for e in row["evidence"])
        if row["category"] == "peer_comparison":
            assert len(row["tickers"]) == 2 and len(row["periods"]) == 1
        if row["category"] == "cross_quarter":
            assert len(row["periods"]) >= 2 and len(row["tickers"]) == 1
    calls = [x for x in suite if x["category"] == "earnings_call"]
    assert len({e["quote"] for x in calls for e in x["evidence"]}) == 50
    assert sum("transcript" in x["evidence"][0]["url"] for x in calls) == 38


def test_raw_anchors(suite):
    facts = {(a["ticker"], a["period"], a["metric"]): a["value"] for x in suite
             for a in x["expected"].get("operands", [])}
    assert facts["2330", "2025Q4", "revenue"] == 1046090
    assert facts["2454", "2024Q1", "gross_margin"] == 52.4
    assert facts["2454", "2025Q4", "revenue"] == 150188  # not FY 595966
    assert facts["2330", "2026-12-29", "pe"] == 21.78


def test_fail_closed():
    with pytest.raises(ValueError):
        g.unique("a", "aa")
    with pytest.raises(ValueError):
        g.unique("b", "aa")
    with pytest.raises(ValueError):
        g.validate([])
