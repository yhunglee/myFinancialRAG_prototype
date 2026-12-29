import asyncio
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
import agent_graph
import analyst_nodes


@pytest.mark.parametrize("question,expected", [
    ("分析台積電 2025Q4 的營運表現及風險", "chunk 7"),
    ("台積電 2025Q4 營收變動原因", "證據不足"),
    ("台積電及聯發科 2025Q4 營收成長原因", "單一公司"),
    ("台積電 2025Q3 和 2025Q4 毛利率變動原因", "單一季度"),
])
def test_analyst_graph(monkeypatch, question, expected):
    monkeypatch.setattr(agent_graph, "intent_router", lambda state: dict(companies=["台積電"], periods=["2025Q4"]))
    retrieve = Mock(return_value=dict(documents=["Gross margin was 62.3% in 4Q25, primarily due to cost improvements."],
                                     metadatas=[dict(ticker="2330", year=2025, quarter="Q4", chunk_index=7)]))
    monkeypatch.setattr(analyst_nodes, "rag_service", SimpleNamespace(collection=SimpleNamespace(get=retrieve)))
    result = asyncio.run(agent_graph.build_agent_graph().ainvoke({"question": question}))
    assert expected in result["final_answer"] and not result["sufficient"]
    assert retrieve.call_count == (0 if expected.startswith("單一") else 1)
    if expected == "chunk 7":
        assert set(result["analysis_claims"]) == {"margin", "margin_drivers"}
        assert len(result["analysis_candidates"]) == len(result["analysis_plan"])


@pytest.mark.parametrize("approved", [True, False])
def test_review_gate(monkeypatch, approved):
    monkeypatch.setattr(agent_graph, "intent_router", lambda state: dict(companies=["台積電"], periods=["2025Q4"]))
    docs = ["In 4Q25, revenue was supported by demand.",
            "Gross margin improved in 4Q25, due to cost savings."]
    rows = dict(documents=docs, metadatas=[dict(ticker="2330", year=2025, quarter="Q4", chunk_index=i)
                                         for i in (3, 7)])
    monkeypatch.setattr(analyst_nodes, "rag_service", SimpleNamespace(collection=SimpleNamespace(get=Mock(return_value=rows))))
    text = "需求支撐營收，成本節省則有助於毛利率改善。"
    verdict = '{"revenue":true,"margin":true,"no_extra_claims":true}' if approved else '{}'
    ask = Mock(side_effect=['{"text":"' + text + '"}', verdict])
    monkeypatch.setattr(analyst_nodes, "ask_reasoner", ask)
    result = asyncio.run(agent_graph.build_agent_graph().ainvoke({"question": "台積電 2025Q4 營收與毛利率變動原因"}))
    answer = result["final_answer"]
    assert ask.call_count == 2 and result["sufficient"]
    assert all(doc in answer for doc in docs)
    assert (text in answer) == approved
    if approved:
        assert text + "〔2330.TW 2025Q4，chunk 3〕〔2330.TW 2025Q4，chunk 7〕" in answer
