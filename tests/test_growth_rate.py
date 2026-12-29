"""固定前一輪已驗證金額，真正跑 LangGraph，禁止另外向模型索取百分比。"""
import asyncio
from decimal import Decimal
from unittest.mock import Mock

import pytest
import agent_node as nodes
from agent_graph import build_agent_graph


def evidence():
    return [
        dict(task_id="now", company="台積電", period="2025Q4", topic="營收", answer="NT$1.2 billion"),
        dict(task_id="base", company="台積電", period="2025Q3", topic="營收", answer="NT$1,000 million"),
    ]


def follow_up(items, question="那成長率呢？"):
    return asyncio.run(build_agent_graph().ainvoke({
        "question": question, "previous_validated_evidence": items,
        "chat_history": [{"role": "user", "content": "比較台積電兩季營收"},
                         {"role": "assistant", "content": "請參考兩期資料。"}],
    }))


@pytest.fixture(autouse=True)
def no_inference(monkeypatch):
    monkeypatch.setattr(nodes.client.chat.completions, "parse", Mock(side_effect=AssertionError("unexpected inference")))


@pytest.mark.parametrize("amount,expected", [("1.2", "20.00"), ("0.85", "-15.00"), ("1", "0.00")])
def test_growth(amount, expected):
    items = evidence()
    items[0]["answer"] = f"NT${amount} billion"
    state = follow_up(items)
    result, = state["calculation_results"]
    assert state["reuse_evidence"] and state["sufficient"]
    assert result["operation"] == "growth_rate" and result["unit"] == "%"
    assert result["operand_a"]["task_id"] == "base"
    assert result["result"] == Decimal(expected)
    assert expected + "%" in state["final_answer"]
    assert "2025Q3" in state["final_answer"] and "2025Q4" in state["final_answer"]


@pytest.mark.parametrize("field,value", [("company", "聯發科"), ("topic", "淨利"), ("period", "2025Q4"),
    ("period", "2025"), ("answer", "NT$0 million"), ("answer", "US$1 billion"), ("answer", "未揭露")])
def test_refuse_wrong_base(field, value):
    items = evidence()
    items[1][field] = value
    state = follow_up(items)
    assert state["calculation_required"] and not state["calculation_results"]
    assert "成長率" in state["final_answer"] and "%" not in state["final_answer"]

@pytest.mark.parametrize("quote,ok", [
    ("Net revenue was NT$2 billion, up from NT$1 billion in 3Q25.", True),
    ("Net revenue was NT$2 billion, up from NT$1 billion in 4Q24.", False),
    ("Net profit was NT$2 billion, up from NT$1 billion in 3Q25.", False),
])
def test_comparative_source(monkeypatch, quote, ok):
    collection = Mock()
    collection.get.return_value = {"documents": [quote], "metadatas": [{"year": 2025, "quarter": "Q4"}]}
    monkeypatch.setattr(nodes.rag_service, "collection", collection)
    value = nodes.comparative_revenue(evidence()[1])
    if ok:
        assert "NT$1 billion" in value[0] and value[1] in quote
    else:
        assert value is None


def test_yoy_requires_previous_year():
    result = nodes.calculator({"standalone_question": "台積電的營收年增率？", "evidence": evidence()})
    assert not result["calculation_results"] and "前一年" in result["calculation_error"]
