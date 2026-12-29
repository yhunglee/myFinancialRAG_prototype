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
        operands=[dict(label=str(i), value=i, unit="million") for i in range(count)],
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
