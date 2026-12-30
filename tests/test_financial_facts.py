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

@pytest.mark.parametrize("topic,label", [
    ("稅後淨利", "Net income"), ("歸屬母公司淨利", "Net Income Attributable to the Parent Company"),
    ("營業現金流", "Net Operating Sources/(Uses)"), ("自由現金流", "Free Cash Flow"),
    ("資本支出", "Capital Expenditures"), ("總資產", "Total Assets"),
    ("總負債", "Total Liabilities"), ("股東權益", "Total Shareholders' Equity"),
])
def test_more_rows(topic, label):
    doc = TABLE.replace("Net Sales", label)
    fact = extract_fact(item(doc, topic=topic), "2330.TW")
    assert (fact["value"], fact["currency"], fact["source"]["column"]) == ("2000", "TWD", 2)


@pytest.mark.parametrize("topic,line,value,unit", [
    ("稀釋每股盈餘", "Diluted EPS was NT$19.50 in 4Q25.", "19.50", "per_share"),
    ("EPS", "Basic earnings per share was NT$14.39 in 4Q25.", "14.39", "per_share"),
    ("歸屬母公司淨利", "- l Net  income  attributable to shareholders of the parent company was NT$505.74  billion, up 11.8% from 3Q25.", "505.74", "billion"),
    ("自由現金流", "Free  cash  flow increased by NT$229.22 billion to an inflow of NT$368.60  billion in 4Q25, mainly as a result of sales.", "368.60", "billion"),
])
def test_more_sentences(topic, line, value, unit):
    fact = extract_fact(item(line, topic=topic), "2330.TW")
    assert (fact["value"], fact["unit"], fact["source"]["original_text"]) == (value, unit, line)


@pytest.mark.parametrize("topic,line", [
    ("EPS", "Basic EPS was NT$2 in 4Q25.\nDiluted EPS was NT$2 in 4Q25."),
    ("基本每股盈餘", "Diluted EPS was NT$2 in 4Q25."),
    ("EPS", "Diluted EPS was NT$66.25, up from NT$45.25 in 2024."),
    ("稅後淨利", "Net income attributable to the parent company was NT$2 billion in 4Q25."),
    ("稅後淨利", "Net income before income tax was NT$2 billion in 4Q25."),
    ("營收", "Net revenue was NT$2 billion for 2024, up from NT$1 billion in 3Q25."),
    ("營收", TABLE.replace("|2,000||", "|")),
])
def test_ambiguous_or_wrong_basis(topic, line):
    assert extract_fact(item(line, topic=topic), "2330.TW") is None

@pytest.mark.parametrize("topic,doc,expected", [
    ("營收", LINE, "NT$2 billion"),
    ("EPS", "Diluted EPS was NT$19.50 in 4Q25.", "稀釋每股盈餘為 NT$19.50/股"),
    ("毛利率", "Gross margin was 55.5% in 4Q25.", "55.5%"),
    ("營收", LINE + "\n" + LINE.replace("$2", "$3"), "無法"),
    ("營收", "No amount", "無法"),
])
def test_direct_report(monkeypatch, topic, doc, expected):
    import agent_node as nodes
    monkeypatch.setattr(nodes, "client", None)
    row = dict(item(doc, topic=topic), answer="NT$999 billion", financial_fact={"value": "999"})
    state = dict(standalone_question=f"台積電 2025Q4 {topic}是多少？", evidence=[row],
                 companies=["2330"], periods=["2025Q4"], intent="single_company")
    answer = nodes.report_writer(state)["final_answer"]
    assert expected in answer and "999" not in answer
    if expected == "無法":
        assert nodes.report_writer(state)["sufficient"] is False
    for bad in (dict(state, periods=["2025Q3"]), dict(state, calculation_required=True)):
        result = nodes.report_writer(bad)
        assert not result["sufficient"] and result["missing_information"]
    if expected != "無法":
        assert "2330.TW 2025Q4，chunk 5" in answer
    assert "不一致" in nodes.report_writer(dict(state, periods=["2025Q3"]))["final_answer"]
    assert "計算器" in nodes.report_writer(dict(state, calculation_required=True))["final_answer"]
