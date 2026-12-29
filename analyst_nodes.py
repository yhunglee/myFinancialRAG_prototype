"""分析師專用分支：依公司與季度查詢一次，再分派各項分析。"""
import asyncio
import re
from langgraph.types import Send
from agent_node import entity_normalizer, rag_service, client, MODEL_NAME
from analyst_reasoning import propose, review, evidence, DRAFT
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


def ask_reasoner(prompt, payload):
    fields = ({"text": {"type": "string"}} if prompt == DRAFT else
              {key: {"type": "boolean"} for key in ("revenue", "margin", "no_extra_claims")})
    schema = {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
    # Gemma 的推理 token 也計入上限；截斷時不得把未完成的內容當成覆核結果。
    result = client.with_options(timeout=60, max_retries=0).chat.completions.create(
        model=MODEL_NAME, temperature=0, max_tokens=1536,
        response_format={"type": "json_schema", "json_schema": {"name": "insight", "strict": True, "schema": schema}},
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": payload}],
    )
    if not result.choices or result.choices[0].finish_reason != "stop":
        return None
    return result.choices[0].message.content


def route_reasoning(state):
    return "draft_insight" if evidence(state["analysis_claims"]) else "analyst_report"


def draft_insight(state):
    return {"analysis_draft": propose(state["analysis_claims"], ask_reasoner)}


def review_insight(state):
    return {"analysis_insight": review(state["analysis_claims"], state["analysis_draft"], ask_reasoner)}


def analyst_report(state):
    if state["analysis_error"]:
        return {"final_answer": state["analysis_error"], "sufficient": False,
                "missing_information": [state["analysis_error"]], "failure_type": "missing_evidence"}
    claims = state["analysis_claims"]
    ticker, period = state["analysis_ticker"], state["analysis_period"]
    result = report(state["analysis_plan"], claims, ticker, period)
    if state.get("analysis_insight"):
        citations = "".join(f'〔{ticker} {period}，chunk {claims[key]["quotes"][0]["chunk_index"]}〕'
                            for key in ("revenue_drivers", "margin_drivers"))
        result["final_answer"] += "\n\n**模型綜合解讀（非原文）**\n\n" + state["analysis_insight"] + citations
    return result
