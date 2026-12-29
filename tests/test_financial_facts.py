"""驗證數值必須連回同公司、同指標、同期間的來源。"""
import json
import pytest
from financial_facts import extract_fact
from financial_calculator import calculate, render

LINE = "Net revenue was NT$2 billion, up from NT$1 billion in 3Q25."
TABLE = "Unit: Millions of New Taiwan dollars\n||4Q 2025||3Q 2025||QoQ%|\n|Net Sales|2,000||1,000||100%|"


def item(text=LINE, period="2025Q4", topic="營收", **meta):
    metadata = dict(ticker="2330", year=2025, quarter="Q4", chunk_index=5)
    return dict(company="台積電", topic=topic, period=period, retrieved_contexts=[text], metadata=[{**metadata, **meta}])


@pytest.mark.parametrize("text,period,value,unit", [
    (LINE, "2025Q4", "2", "billion"), (LINE, "2025Q3", "1", "billion"),
    (TABLE, "2025Q4", "2000", "million"), (TABLE, "2025Q3", "1000", "million"),
    ("Net revenue was US$2.50 billion in 4Q25.", "2025Q4", "2.50", "billion"),
])
def test_source(text, period, value, unit):
    fact = extract_fact(item(text, period), "2330.TW")
    assert (fact["period"], fact["value"], fact["unit"]) == (period, value, unit)
    assert fact["source"]["original_text"] in text
    assert fact["source"]["document_period"] == "2025Q4"
    assert json.loads(json.dumps(fact)) == fact


@pytest.mark.parametrize("record", [
    item(ticker="2454"), item(chunk_index=None), item(period="2024Q4"), item(topic="毛利"),
    item(LINE.replace("NT$2", "NT$-2")), item("## Full Year 2025\n"+LINE),
    item(TABLE.splitlines()[-1]), item(TABLE.replace("2,000", "(2,000)")),
    item(TABLE.replace("3Q 2025", "4Q 2025")), item(TABLE.replace("New Taiwan dollars", "dollars")),
    item(LINE+"\n"+LINE.replace("NT$2", "NT$3")), item("Net revenue was NT$4 billion in 3Q25."),
])
def test_unverified(record):
    assert extract_fact(record, "2330.TW") is None


def test_duplicate_and_margin():
    assert extract_fact(item(LINE+"\n"+TABLE), "2330.TW")["value"] == "2"
    fact = extract_fact(item("Gross margin was 55.5% in 4Q25.", topic="毛利率"), "2330.TW")
    assert fact["currency"] is None and fact["unit"] == "%" and fact["value"] == "55.5"


@pytest.mark.parametrize("answer,valid", [("NT$2000 million", True), ("NT$2000 billion", False), ("US$2 billion", False)])
def test_crosscheck(answer, valid):
    records = {}
    for key, period, text in [("E1", "2025Q4", answer), ("E2", "2025Q3", "NT$1 billion")]:
        row = item(period=period)
        records[key] = dict(row, evidence_id=key, answer=text, financial_fact=extract_fact(row, "2330.TW"))
    output = calculate("growth_rate", records, list(records))
    if not valid:
        assert not output["calculation_results"] and "不一致" in output["calculation_error"]
    else:
        result, = output["calculation_results"]
        assert result["result"] == 100 and result["operand_b"]["unit"] == "billion"
        assert "chunk 5" in render(result)
