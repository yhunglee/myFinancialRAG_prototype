import pytest
from financial_analyst import select_sources, section_claim, verified, report

TICKER, PERIOD = "2330.TW", "2025Q4"
META = dict(ticker="2330", year=2025, quarter="Q4", chunk_index=8)
LINE = "In the fourth quarter, revenue increased 5.7% as our business was supported by strong demand for our leading-edge process technologies."


def claim(section, text):
    return section_claim(section, TICKER, PERIOD, [(text, META)])


@pytest.mark.parametrize("line", [LINE[:-1], LINE.replace("fourth", "third"),
    LINE.replace("fourth quarter", "fourth quarter of 2024"), LINE.replace("supported", "not supported"),
    "In the fourth quarter, revenue rose. Demand increased.",
    "In the fourth quarter, revenue rose, gross margin increased due to demand.",
    "Revenue increased in 3Q25, compared with 4Q25, driven by demand.",
    LINE + "\n" + LINE.replace("strong demand", "higher prices")])
def test_no_invented_cause(line):
    assert not claim("revenue_drivers", line)


def test_verify_and_partial():
    c = claim("revenue_drivers", LINE)
    assert verified("revenue_drivers", c, TICKER, PERIOD, [(LINE, META)])
    assert not verified("margin_drivers", c, TICKER, PERIOD, [(LINE, META)])
    r = report(["revenue_drivers", "risk"], {"revenue_drivers": c}, TICKER, PERIOD)
    assert not r["sufficient"] and r["missing_information"] == ["風險"]
    assert "先進製程" in r["final_answer"] and "chunk 8" in r["final_answer"]
    c["quotes"][0]["original_text"] = "AI"
    assert not verified("revenue_drivers", c, TICKER, PERIOD, [(LINE, META)])


def test_scope():
    for wrong in [dict(META, ticker="2454"), dict(META, year=2024), dict(META, quarter="Q3")]:
        assert not select_sources(dict(documents=[LINE], metadatas=[wrong]), TICKER, PERIOD)
    assert not select_sources(dict(documents=[LINE, "other"], metadatas=[META, META]), TICKER, PERIOD)


def test_figures():
    line = "Gross margin was 62.3% in 4Q25, primarily due to higher utilization."
    assert claim("margin", line)["text"] == "62.3%"
    assert claim("margin_drivers", line)
    assert not claim("margin", line + "\n" + line.replace("62", "60"))
    assert not claim("risk", line) and not claim("outlook", line)
    assert claim("outlook", "We expect sales to rise.")["kind"] == "management_statement"
    assert claim("risk", "Risks include currency volatility.")
