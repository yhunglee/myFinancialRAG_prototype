import pytest
from research_router import research_type_router


@pytest.mark.parametrize("question,kind,plan", [
    ("台積電營收為何？", "quantitative", []),
    ("分析台積電 EPS", "qualitative", ["unsupported"]),
    ("分析營收展望", "qualitative", ["outlook"]),
    ("台積電營收是多少？", "quantitative", []),
    ("兩家營收相差多少？", "quantitative", []),
    ("毛利率季增幾個百分點？", "quantitative", []),
    ("營收成長原因？", "qualitative", ["revenue_drivers"]),
    ("Why did gross margin improve?", "qualitative", ["margin_drivers"]),
    ("管理層展望及風險", "qualitative", ["outlook", "risk"]),
    ("營收是多少，成長主因呢？", "hybrid", ["revenue", "revenue_drivers"]),
    ("分析營運表現與風險", "hybrid", ["revenue", "margin", "revenue_drivers", "margin_drivers", "risk"]),
])
def test_router(question, kind, plan):
    assert research_type_router({"standalone_question": question}) == {"research_type": kind, "analysis_plan": plan}
