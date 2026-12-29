import asyncio
from decimal import Decimal, getcontext
from quarterly_research import shift, window, change, research, route, read_book


class Local:
    def __init__(self, rows):
        self.rows = rows

    def get(self, where, include, **kwargs):
        rows = [(d, m) for d, m in self.rows if m["ticker"] == where["ticker"]]
        return {"documents": [d for d, _ in rows], "metadatas": [m for _, m in rows]}


def row(period, revenue, margin, i=1, ticker="2330"):
    q = period[-1] + "Q" + period[2:4]
    return (f"Net revenue was NT${revenue} billion in {q}.\nGross margin was {margin}% in {q}.",
            dict(ticker=ticker, year=int(period[:4]), quarter=period[-2:], chunk_index=i))


def test_period_order():
    assert shift("2025Q1", -1) == "2024Q4"
    assert window("最近四季", "2025Q2") == ["2024Q3", "2024Q4", "2025Q1", "2025Q2"]
    assert window("2024Q4 至 2025Q2", None) == ["2024Q4", "2025Q1", "2025Q2"]
    assert window("2025Q1-Q3", None) == ["2025Q1", "2025Q2", "2025Q3"]
    assert not window("2025Q5", "2025Q2")
    assert not window("2024年", "2025Q2")
    assert not window("最近99季", "2025Q2")


def test_graph_route_keeps_calculations():
    assert route({"question": "台積電最近四季營收趨勢"}) == "quarterly_research"
    assert route({"question": "台積電營收季增多少？"}) == "intent_router"
    assert route({"reuse_evidence": True}) == "calculator"


def test_verified_change_and_reversal():
    db = Local([row("2025Q1", 120, 50), row("2024Q4", 100, 52), row("2025Q2", 90, 49), row("2024Q2", 80, 48)])
    result = asyncio.run(research({"question": "分析台積電最近三季營收及毛利率趨勢"}, db))
    answer = result["final_answer"]
    assert "-25.00%" in answer and "+12.50%" in answer and "由升轉降" in answer
    assert "-1.00 個百分點" in answer and "2330.TW 2024Q2，chunk 1" in answer
    assert answer.index("2024Q4") < answer.index("2025Q1")


def test_incompatible_and_zero():
    x = dict(value="2", unit="billion", currency="TWD", metric="revenue", ticker="2330.TW")
    y = dict(x, value="1000", unit="million")
    assert change(x, y) == Decimal(100)
    for wrong in (dict(currency="USD"), dict(value="0"), dict(metric="assets"), dict(ticker="NVDA")):
        assert change(x, {**y, **wrong}) is None


def test_gaps_are_not_adjacent():
    db = Local([row("2025Q1", 90, 40), row("2025Q3", 108, 45)])
    result = asyncio.run(research({"question": "台積電近三季營收趨勢"}, db))
    assert "2025Q2" in result["final_answer"] and not result["sufficient"]
    assert "+20.00%" not in result["final_answer"]


def test_health_route():
    db = Local([row("2025Q4", 108, 45)])
    result = asyncio.run(research({"question": "台積電財務健康分析"}, db))
    assert "毛利率 45%" in result["final_answer"] and "ROE" in result["final_answer"]
    assert not result["sufficient"]


def test_call_and_actual_across_years():
    guide = "CFO: We expect 1Q26 revenue to be between NT$10 billion and NT$12 billion."
    db = Local([(guide, row("2025Q4", 1, 1)[1]), row("2026Q1", 11, 40)])
    result = asyncio.run(research({"question": "台積電 2025Q4 至 2026Q1 法說會財測與實績"}, db))
    assert "符合財測" in result["final_answer"] and "法說會 CFO" in result["final_answer"]


def test_assumptions_are_not_tickers_or_dates():
    db = Local([row("2025Q4", 108, 45)])
    params = " 估值 股價=TWD120 股數=1億股 近四季EPS=TWD10 每股淨值=TWD20 fcfe=TWD10億 growth=4% discount=9% terminal=2% years=5 bear=1% bull=7% step=1%"
    result = asyncio.run(research({"question": "台積電" + params}, db))
    assert result["sufficient"] and "158.75" in result["final_answer"]
    assert "139.55～180.14" in result["final_answer"]
    assert not asyncio.run(research({"question": "台積電與聯發科" + params}, db))["sufficient"]
