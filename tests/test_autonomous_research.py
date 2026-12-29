import asyncio
from quarterly_research import research, route
from autonomous_research import cross_check, design, debate


class Filings:
    def __init__(self):
        self.calls = []

    def get(self, where, include):
        self.calls.append(where)
        rows = [("Net revenue was NT$125 billion in 4Q25.\nGross margin was 50% in 4Q25.", 2025, "Q4"),
                ("Net revenue was NT$100 billion in 4Q24.\nGross margin was 55% in 4Q24.", 2024, "Q4")]
        if "$and" in where:
            ticker, year, quarter = [next(iter(x.values())) for x in where["$and"]]
            rows = [r for r in rows if r[1:] == (year, quarter)]
        else:
            ticker = where["ticker"]
        return dict(documents=[r[0] for r in rows], metadatas=[dict(ticker=ticker, year=y, quarter=q, chunk_index=2) for _, y, q in rows])


def test_plan_selects_tools_by_question():
    assert route({"question": "自主研究台積電"}) == "quarterly_research"
    assert "peer" not in design([], 1) and "peer" in design([], 2)
    assert "valuation" in design(["valuation"], 1)


def test_gap_driven_second_search_and_counter_case():
    db = Filings()
    result = asyncio.run(research({"question": "自主研究台積電 2025Q4"}, db))
    answer = result["final_answer"]
    assert "研究計畫" in answer and "追加查核" in answer
    assert "營收年增 +25.00%" in answer and "毛利率年減 5.00 個百分點" in answer
    assert "反方" in answer and "2024Q4，chunk 2" in answer
    assert 1 < len(db.calls) <= 6
    assert len({str(k) for k in db.calls}) == len(db.calls)
    assert not result["sufficient"]


def test_check_removes_conflicting_comparison():
    fact = dict(value="120", currency="TWD", unit="million", ticker="2330.TW", metric="revenue", period="2025Q1")
    primary = {"revenue": fact}
    assert cross_check(primary, {"revenue": dict(fact, value="0.12", unit="billion")}) == (1, [])
    assert cross_check(primary, {"revenue": dict(fact, value="100")}) == (0, ["revenue"])
    assert not primary


def test_no_evidence_has_no_conviction():
    support, risks = debate("2330.TW", "2025Q4", {})
    assert not support and not risks


def test_question_with_one_company_does_not_invent_peers():
    result = asyncio.run(research({"question": "從競爭力與估值分析台積電是否值得長期投資"}, Filings()))
    assert "同業樣本" in result["final_answer"] and "2330.TW" in result["final_answer"]
    assert "2454.TW" not in result["final_answer"]
