from decimal import localcontext

import pytest

from financial_facts import extract_fact
from health_analysis import augment, health

TICKER = "2330.TW"
PERIOD = "2025Q1"
META = dict(ticker="2330", year=2025, quarter="Q1", chunk_index=1)


def facts(period=PERIOD, **amounts):
    return {name: dict(company="台積電", ticker=TICKER, period=period, metric=name,
                       value=str(amount), unit="million", currency="TWD",
                       source=dict(document_period=period, chunk_index=i, context_index=i,
                                   original_text=f"{name} {amount}", column=None))
            for i, (name, amount) in enumerate(amounts.items(), 1)}


def test_average_balances_and_citations_across_year_boundary():
    current = facts(net_income=30, revenue=600, equity=400, assets=1500,
                    liabilities=1100, operating=90, gross=180, ocf=60, capex=15)
    opening = facts("2024Q4", equity=200, assets="1.5")
    opening["assets"]["unit"] = "billion"
    with localcontext() as ctx:
        ctx.prec = 4
        lines, missing = health(TICKER, PERIOD, current, opening)
        assert ctx.prec == 4
    text = "\n".join(lines)
    for result in ["10.00%", "2.00%", "0.40 倍", "73.33%", "15.00%", "30.00%", "5.00%", "45"]:
        assert result in text
    assert "未年化" in text
    roe = next(line for line in lines if "ROE" in line)
    for cite in ["2025Q1，chunk 1", "2025Q1，chunk 3", "2024Q4，chunk 1"]:
        assert cite in roe
    assert not any("ROE" in m or "ROA" in m for m in missing)


@pytest.mark.parametrize("change", [dict(period="2024Q3"), dict(ticker="2454.TW"),
    dict(metric="equity"), dict(currency="USD"), dict(unit="%"), dict(source={}),
    dict(value="NaN"), dict(value="0"), dict(value="-10")])
def test_no_end_only_or_unverified_average(change):
    current = facts(net_income=10, assets=100, revenue=200)
    opening = facts("2024Q4", assets=50)
    opening["assets"].update(change)
    lines, missing = health(TICKER, PERIOD, current, opening)
    assert any("ROA" in m for m in missing)
    assert not any("ROA" in line or "總資產週轉率" in line for line in lines)


def test_no_parent_substitution_or_division_by_zero():
    current = facts(parent_income=20, revenue=0, assets=100, equity=80)
    lines, missing = health(TICKER, PERIOD, current, facts("2024Q4", equity=50, assets=80))
    assert not any("ROE" in line or "ROA" in line or "淨利率" in line for line in lines)
    assert any("ROE" in m for m in missing)


def test_reported_margin_and_negative_cash_flow():
    doc = "Gross margin was 62.3% in 1Q25."
    current = facts(ocf=50, capex=75)
    current["gross_margin"] = extract_fact(dict(company="台積電", period=PERIOD, topic="毛利率",
        retrieved_contexts=[doc], metadata=[META]), TICKER)
    lines, _ = health(TICKER, PERIOD, current, {})
    assert any("62.3%" in line and "chunk 1" in line for line in lines)
    assert any("-25" in line and "chunk 1" in line and "chunk 2" in line for line in lines)


DAYS = "Days of receivable increased 1 day to 26 days in 1Q25.\nDays of inventory was flat at 74 days in 1Q25."
HEADER = "| IV - 1. Quarterly Cash Flow Analysis (In NT$ billions) | 1Q25 | 4Q24 | 1Q24 |\n"
BRIDGE = "|---|---|---|---|\n| Income before Tax | 592.36 | 525.37 | 448.80 |\n| Depreciation & Amortization | 162.11 | 162.79 | 170.38 |\n| Other Operating Sources/(Uses) | (28.96) | (261.33) | 1.03 |\n"
ROW = "| Net Operating Sources/(Uses) | 725.51 | 426.83 | 620.21 |\n"


def split_table(header=HEADER, row=ROW):
    return [(header + BRIDGE, META), (BRIDGE[-150:] + row, dict(META, chunk_index=2))]


def test_overlapping_table_and_explicit_days():
    sources = split_table() + [(DAYS, dict(META, chunk_index=3))]
    extra = augment(TICKER, PERIOD, sources, {})
    assert extra["ocf"]["value"] == "725.51"
    lines, _ = health(TICKER, PERIOD, extra, {})
    assert any("725.51" in line and "chunk 1" in line and "chunk 2" in line for line in lines)
    for n in (26, 74):
        assert any(f"{n} 天" in line and "chunk 3" in line for line in lines)
    assert "ocf" not in augment(TICKER, PERIOD, sources, facts(ocf=5))


@pytest.mark.parametrize("sources", [split_table(HEADER.replace("1Q25", "2Q25")),
    split_table(HEADER.replace("NT$", "NT$ US$")), split_table(row=ROW.replace("725.51", "")),
    split_table(row=ROW + ROW.replace("725.51", "711.00")),
    [split_table()[0], (BRIDGE[-149:] + ROW, dict(META, chunk_index=2))],
    [split_table()[0], (BRIDGE[-150:] + ROW, dict(META, chunk_index=3))],
    [(DAYS, dict(META, ticker="2454"))], [(DAYS.replace("1Q25", "1Q24"), META)],
    [(DAYS + "\n" + DAYS.replace("26", "27").replace("74", "77"), META)]])
def test_rejects_unverifiable_supplements(sources):
    assert not augment(TICKER, PERIOD, sources, {})


def test_conflicting_direct_ocf_cannot_be_revived_by_augment():
    sources = split_table() + [("Operating cash flow was NT$999 billion in 1Q25.", dict(META, chunk_index=3))]
    assert not augment(TICKER, PERIOD, sources, {})


def test_liquidity_requires_total_rows_and_correct_column():
    doc = ("| III - 1. Liquidity Analysis (Balance Sheet Items) (In NT$ billions) | 1Q25 | 4Q24 | 1Q24 |\n"
           "| Total Current Assets | 3,817.13 | 3,436.02 | 3,088.35 |\n"
           "| Total Current Liabilities | 1,458.02 | 1,275.91 | 1,264.53 |\n")
    extra = augment(TICKER, PERIOD, [(doc, META)], {})
    lines, missing = health(TICKER, PERIOD, extra, {})
    assert any("流動比率" in line and "2.62 倍" in line and line.count("chunk 1") == 2 for line in lines)
    assert any("負債比率" in m for m in missing)
    assert not augment(TICKER, PERIOD, [(doc.replace("Total Current", "Other Current"), META)], {})
