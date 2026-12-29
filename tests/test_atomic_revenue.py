from unittest.mock import Mock
import pytest
from entity_normalizer import StockEntityNormalizer
from financial_calculator import calculate
from financial_facts import extract_fact
from myrag_module import FinancialRAGService


def build(texts, ticker="2330"):
    service = FinancialRAGService.__new__(FinancialRAGService)
    service.normalizer = StockEntityNormalizer()
    service.llm_client = Mock()
    service.llm_model = "offline-test"
    service.llm_client.chat.completions.create.return_value.choices = [Mock(message=Mock(content="未確認"))]
    docs = {ticker: texts}
    metas = {ticker: [dict(ticker=ticker, year=2025, quarter="Q4", chunk_index=i) for i in range(len(texts))]}
    service._prepare_task_retrieval = Mock(return_value=(docs, metas))
    return service


def test_no_model_rewriting_amounts_before_calculator():
    evidence = {}
    for ticker, company, raw in [("2330", "台積電", "1,046.09 billion"), ("2454", "聯發科", "150,188 million")]:
        service = build([f"Net revenue was NT${raw} in 4Q25."], ticker)
        task = dict(company=company, topic="營收", period="2025Q4", query=f"Retrieve the revenue for {company} for 2025Q4.")
        answer, docs, meta = service.rag_task(task, 5)
        service.llm_client.chat.completions.create.assert_not_called()
        item = dict(task, answer=answer, evidence_id=ticker, retrieved_contexts=docs[ticker], metadata=meta[ticker])
        item["financial_fact"] = extract_fact(item, ticker + ".TW")
        evidence[ticker] = item
    result, = calculate("difference", evidence, list(evidence))["calculation_results"]
    assert result["result"] == 895902
    assert all(x["origin"] == "retrieved_context" for x in result["operands"])


@pytest.mark.parametrize("texts", [["Revenue was NT$1 billion in 4Q25.", "Revenue was NT$2 billion in 4Q25."],
                                    ["Revenue was NT$1 billion in 3Q25."]])
def test_never_accept_unverified_revenue(texts):
    service = build(texts)
    service.llm_client.chat.completions.create.return_value.choices[0].message.content = "營收 NT$999 billion"
    task = dict(company="台積電", period="2025Q4", topic="營收", query="台積電 2025Q4 營收")
    answer, _, _ = service.rag_task(task, 5)
    assert "NT$" not in answer
    assert "無法" in answer
    service.llm_client.chat.completions.create.assert_not_called()


def test_legacy_retrieval_cannot_bypass_revenue_check():
    service = build(["Revenue was NT$1 billion in 3Q25."])
    docs, meta = service._prepare_task_retrieval.return_value
    service._prepare_task_retrieval.side_effect = ValueError("fallback")
    service._rag_core = Mock(return_value=([], docs, meta))
    task = dict(company="台積電", period="2025Q4", topic="營收", query="台積電 2025Q4 營收")
    answer, contexts, metadata = service.rag_task(task, 5)
    assert "無法" in answer and (contexts, metadata) == (docs, meta)
    service.llm_client.chat.completions.create.assert_not_called()


def test_annual_revenue_keeps_existing_generation_path():
    service = build(["Annual revenue was NT$4 billion in 2025."])
    task = dict(company="台積電", period="2025", topic="營收", query="台積電 2025 全年營收")
    service.rag_task(task, 5)
    service.llm_client.chat.completions.create.assert_called_once()
