"""分析師專用分支：依公司與季度查詢一次，再分派各項分析。"""
import asyncio
import re
from langgraph.types import Send
from agent_node import entity_normalizer, rag_service
from financial_analyst import section_claim, select_sources, verified, report


def scope(state):
    question = state["standalone_question"]
    entities = entity_normalizer.extract_entities_from_text(question)
    tickers = {item["canonical_ticker"] for item in entities}
    for name in state.get("companies", []):
        meta = entity_normalizer.normalize(name)
        if not meta:
            return None
        tickers.add(meta["canonical_ticker"])
    periods = {p.upper() for p in state.get("periods", [])}
    for year, q in re.findall(r"(20\d\d)\s*年?\s*(?:Q|第)\s*([1-4一二三四])", question, re.I):
        periods.add(year + "Q" + q.translate(str.maketrans("一二三四", "1234")))
    if len(tickers) != 1 or len(periods) != 1 or state.get("intent") == "peer_comparison":
        return None
    period = periods.pop()
    if not re.fullmatch(r"20\d\dQ[1-4]", period):
        return None
    return tickers.pop(), period


async def analyst_retrieve(state):
    target = scope(state)
    if not target:
        return {"analysis_sources": [], "analysis_error": "請指定單一公司與單一季度，例如：分析台積電 2025Q4 的營運表現。"}
    ticker, period = target
    # 同一份季報的原因和數值可能分散在不同段落，不依賴向量 top-k 的命中順序。
    where = {"$and": [{"ticker": ticker.split('.')[0]}, {"year": int(period[:4])}, {"quarter": period[4:]}]}
    rows = await asyncio.to_thread(rag_service.collection.get, where=where, include=["documents", "metadatas"])
    sources = select_sources(rows, ticker, period)
    return {"analysis_sources": sources, "analysis_ticker": ticker, "analysis_period": period,
            "analysis_error": "" if sources else f"{ticker} {period}：未取得可核對的單季財報，無法分析。"}


def dispatch_sections(state):
    if state["analysis_error"]:
        return "analyst_report"
    return [Send("analyst_section", {"section": key, "sources": state["analysis_sources"],
                                    "ticker": state["analysis_ticker"], "period": state["analysis_period"]})
            for key in state["analysis_plan"]]


def analyst_section(task):
    key = task["section"]
    claim = section_claim(key, task["ticker"], task["period"], task["sources"])
    return {"analysis_candidates": [(key, claim)]}


def verify_claims(state):
    # 檢查項目名稱和原文，避免平行任務的完成順序改變報告內容。
    accepted = {key: claim for key, claim in state["analysis_candidates"]
                if key in state["analysis_plan"] and verified(key, claim, state["analysis_ticker"],
                                                          state["analysis_period"], state["analysis_sources"])}
    return {"analysis_claims": accepted}


def analyst_report(state):
    if state["analysis_error"]:
        return {"final_answer": state["analysis_error"], "sufficient": False,
                "missing_information": [state["analysis_error"]], "failure_type": "missing_evidence"}
    return report(state["analysis_plan"], state["analysis_claims"], state["analysis_ticker"], state["analysis_period"])
