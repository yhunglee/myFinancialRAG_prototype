"""Calculator 計畫不完整時，報告不得自行補算差額。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import agent_node as nodes


@pytest.mark.parametrize("operation,count", [("difference", 0), ("difference", 1), ("difference", 3), ("none", 0)])
def test_required_but_unavailable(monkeypatch, operation, count):
    plan = nodes.CalculationPlan(
        calculation_required=True,
        operation=operation,
        evidence_ids=[f"E{i+1}" for i in range(count)],
    )
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=plan))])
    parse = Mock(side_effect=[response])
    monkeypatch.setattr(nodes.client.chat.completions, "parse", parse)
    state = {"standalone_question": "兩家公司營收相差多少？", "evidence": []}
    state.update(nodes.calculator(state))
    assert state["calculation_required"] is True
    assert state["calculation_results"] == []
    answer = nodes.report_writer(state)["final_answer"]
    assert "無法" in answer and "差額" in answer
    parse.assert_called_once()

@pytest.mark.parametrize("left,right,allowed", [
    ("NT$2 billion", "US$800 million", False),
    ("20 億新台幣", "800 百萬美元", False),
    ("USD 2 billion", "TWD 800 million", False),
    ("NT$2 billion", "TWD 800 Millions of New Taiwan dollars", True),
    ("US$2 billion", "USD 800 million", True),
])
def test_currency_guard(monkeypatch, left, right, allowed):
    plan = nodes.CalculationPlan(
        calculation_required=True, operation="difference",
        evidence_ids=["E1", "E2"],
    )
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=plan))])
    parse = Mock(return_value=response)
    monkeypatch.setattr(nodes.client.chat.completions, "parse", parse)
    state = {"standalone_question": "兩家公司營收相差多少？",
             "evidence": [{"answer": left}, {"answer": right}]}
    state.update(nodes.calculator(state))
    assert state["calculation_required"] is True
    if allowed:
        assert state["calculation_results"][0]["result"] == 1200
    else:
        assert state["calculation_results"] == []
        assert "幣別" in nodes.report_writer(state)["final_answer"]
    parse.assert_called_once()

@pytest.mark.parametrize("ids,left,right,expected", [
    (["E2", "E1"], "NT$1,234,567.89 million", "NT$1 million", "1234566.89"),
    (["E2", "E1"], "新台幣2十億元", "800 百萬元新台幣", "1200"),
    (["E1", "E1"], "NT$2 billion", "NT$1 billion", None),
    (["E1", "E9"], "NT$2 billion", "NT$1 billion", None),
    (["E1", "E2"], "NT$2 billion 或 NT$3 billion", "NT$1 billion", None),
    (["E1", "E2"], "缺少營收", "NT$1 billion", None),
    (["E1", "E2"], "NT$1,23 million", "NT$1 billion", None),
    (["E1", "E2"], "(NT$2 million)", "NT$1 billion", None),
    (["E1", "E2"], "NT$2 million", "1 billion", None),
])
def test_operand_grounding(monkeypatch, ids, left, right, expected):
    from decimal import Decimal
    plan = nodes.CalculationPlan(calculation_required=True, operation="difference", evidence_ids=ids)
    assert set(plan.model_dump()) == {"calculation_required", "operation", "evidence_ids"}
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=plan))])
    monkeypatch.setattr(nodes.client.chat.completions, "parse", Mock(return_value=response))
    state = {"standalone_question": "甲乙營收相差多少？", "evidence": [
        {"task_id": "a", "company": "甲", "answer": left},
        {"task_id": "b", "company": "乙", "answer": right},
        {"task_id": "c", "company": "丙", "answer": "US$3 million"},
    ]}
    output = nodes.calculator(state)
    assert output["calculation_required"] is True
    results = output["calculation_results"]
    if expected is None:
        assert results == []
    else:
        assert results[0]["result"] == Decimal(expected)
        source = results[0]["operand_a"]
        assert (source["task_id"], source["evidence_id"], source["currency"]) == ("b", "E2", "TWD")
        assert source["source_text"] in right
