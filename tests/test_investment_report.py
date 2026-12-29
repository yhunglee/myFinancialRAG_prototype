import asyncio
from quarterly_research import research, route
from investment_report import attachment


class Store:
    def get(self, where, include):
        if "$and" in where:
            assert where["$and"][1] == {"year": 2025}
        meta = dict(ticker="2330", year=2025, quarter="Q4", chunk_index=4)
        return dict(documents=["Net revenue was NT$125 billion in 4Q25.\nGross margin was 50% in 4Q25.\nRisks include supply disruption."], metadatas=[meta])


def test_markdown_report():
    state = {"question": "台積電 2025Q4 投資研究報告"}
    assert route(state) == "quarterly_research"
    result = asyncio.run(research(state, Store()))
    text = result["final_answer"]
    assert all(x in text for x in ["投資研究報告", "證據信心", "情境", "反方", "多方", "估值", "風險揭露", "2330.TW 2025Q4，chunk 4"])
    assert "即時行情" in text and "低" in text and not result["sufficient"]
    name, data = attachment(result)
    assert name == "research-2330.TW-2025Q4.md" and data.decode("utf-8") == text


def test_no_export_on_regular_or_invalid_request():
    for question in ("台積電 2025Q4 健檢", "投資研究報告", "台積電 2025Q6 投資報告"):
        assert attachment(asyncio.run(research({"question": question}, Store()))) is None


def test_scenarios_survive_incomplete_filing():
    q = "TSMC 2025Q4 investment report price=TWD120 shares=100000000 ttm_eps=TWD10 bvps=TWD20 fcfe=TWD1billion growth=4% discount=9% terminal=2% years=5 bear=1% bull=7% step=1%"
    answer = asyncio.run(research({"question": q}, Store()))["final_answer"]
    assert "139.55～180.14" in answer and "使用者假設" in answer and "12.00 倍" in answer


def test_summary_and_trend_use_verified_operands_when_no_reported_rate():
    class Tables(Store):
        def get(self, where, include):
            data = super().get(where, include)
            data["documents"] = ["| NT$ millions | 4Q25 | 4Q24 |\n| Net revenue | 150188 | 138043 |\n| Gross profit | 69281 | 67001 |"]
            return data
    answer = asyncio.run(research({"question": "台積電 2025Q4 投資報告"}, Tables()))["final_answer"]
    assert "毛利率年減 2.41 個百分點" in answer and "營收成長但毛利率下滑" in answer
    assert "46.13%" in answer and "毛利 ÷ 營收" in answer
