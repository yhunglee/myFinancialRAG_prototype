"""估值僅使用同口徑的財報數字與明示的情境參數。"""
from decimal import getcontext, localcontext

import pytest

from financial_facts import extract_fact
from valuation_analysis import valuation


PERIODS = ["2024Q4", "2025Q1", "2025Q2", "2025Q3"]
DCF = "DCF fcfe=USD100million shares=10million growth=0% discount=10% terminal=0% years=5"


def evidence():
    facts = {}
    for i, period in enumerate(PERIODS):
        text = "\n".join(f"{label} was NT${amount} in {period[-1]}Q{period[2:4]}." for label, amount in (
            ("Diluted EPS", "2.5"), ("Total equity", "2 billion"), ("Free cash flow", "25 million")))
        meta = dict(ticker="2330", year=period[:4], quarter=period[4:], chunk_index=i)
        facts[period] = {key: extract_fact(dict(company="台積電", period=period, topic=label,
                         retrieved_contexts=[text], metadata=[meta]), "2330.TW") for key, label in
                         [("diluted_eps", "diluted eps"), ("equity", "total equity"), ("fcf", "free cash flow")]}
    return facts


def report(question, facts=None, periods=PERIODS):
    lines, missing = valuation("2330.TW", periods, facts or {}, question)
    return "\n".join(lines), missing


def test_multiples_from_real_extractor():
    text, missing = report("本益比、股價淨值比 股價=NT$120，股數=1億股", evidence())
    assert not missing and "12.00 倍" in text and "6.00 倍" in text
    assert "稀釋" in text and "使用者假設" in text and "代理" in text
    for i, period in enumerate(PERIODS):
        assert f"〔2330.TW {period}，chunk {i}〕" in text


@pytest.mark.parametrize("key,value", [("ticker", "2454.TW"), ("period", "2025Q3"), ("currency", "USD"),
                                       ("metric", "basic_eps"), ("value", "NaN"), ("source", {})])
def test_misaligned_fact_blocks_only_pe(key, value):
    facts = evidence()
    facts[PERIODS[0]]["diluted_eps"][key] = value
    text, missing = report("P/E P/B price=TWD120 shares=100 million", facts)
    assert missing and "12.00 倍" not in text and "6.00 倍" in text


def test_no_quarter_annualization_or_fx():
    for periods, price in [(PERIODS[1:], "TWD120"), (["2024Q2", *PERIODS[1:]], "TWD120"), (PERIODS, "USD120")]:
        text, missing = report(f"PE price={price}", evidence(), periods)
        assert missing and " 倍" not in text


def test_explicit_multiples_without_evidence():
    text, missing = report("PE PB price=USD120 ttm_eps=USD10 bvps=USD20")
    assert not missing and "12.00 倍" in text and "6.00 倍" in text and "chunk" not in text


def test_dcf_constant_perpetuity_and_local_context():
    with localcontext() as ctx:
        ctx.prec = 6
        text, missing = report(DCF)
        assert getcontext().prec == 6
    assert not missing and "USD 100.00/股" in text and "使用者假設" in text
    assert "合理價區間：" not in text


def test_scenarios_and_sensitivity():
    question = ("DCF 股東自由現金流=新台幣1億 股數=1千萬股 成長率=0% 折現率=10% "
                "永續成長率=0% 年數=1 悲觀成長率=-10% 樂觀成長率=10% 折現變動=1%")
    text, missing = report(question)
    assert not missing and "合理價區間：TWD 90.00～110.00/股" in text
    for item in ("樂觀", "基準", "悲觀", "敏感度", "111.11", "90.91"):
        assert item in text


def test_reported_fcf_requires_explicit_proxy_consent():
    question = DCF.replace("fcfe=USD100million", "")
    text, missing = report(question, evidence())
    assert missing and "100.00/股" not in text
    text, missing = report(question + " fcfe=ttm_fcf", evidence())
    assert not missing and "TWD 100.00/股" in text and "代理" in text
    assert text.count("chunk") == 4


@pytest.mark.parametrize("before,after", [("10%", "0%"), ("terminal=0%", "terminal=10%"),
    ("growth=0%", "growth=-100%"), ("10%", "10"), ("years=5", "years=1.5"), ("years=5", "years=999"),
    ("10million", "0"), ("10million", "10foo"), ("10million", "-1"), ("USD100million", "USD1,00"),
    ("USD100million", "100million"), ("USD100million", "USD1e9"), ("USD100million", "USD-1"),
    ("growth=0%", "growth=0% 成長率=1%"), ("fcfe", "fcff"), ("discount", "wacc")])
def test_invalid_or_missing_inputs_never_produce_a_price(before, after):
    text, missing = report(DCF.replace(before, after))
    assert missing and "/股" not in text


def test_invalid_scenario_retains_base_only():
    text, missing = report(DCF + " bear=5% bull=10% step=10%")
    assert missing and "USD 100.00/股" in text and "合理價區間：" not in text


def test_no_implicit_assumptions():
    text, missing = report("估值", evidence())
    assert missing and "股價" in text and "折現率" in text and "股數" in text
    assert " 倍" not in text and "合理價區間：" not in text


def test_range_from_discount_grid_alone():
    text, missing = report("合理價區間 " + DCF + " step=1%")
    assert not missing and "合理價區間：USD 90.91～111.11/股" in text


def test_numbers_with_commas_and_spaces():
    text, missing = report("PE price=USD1,200, ttm_eps=USD20.")
    assert not missing and "60.00 倍" in text


def test_does_not_use_future_disclosure_for_historical_valuation():
    facts = evidence()
    facts[PERIODS[-1]]["equity"]["source"]["document_period"] = "2025Q4"
    text, missing = report("PB price=TWD120 shares=100million", facts)
    assert missing and " 倍" not in text


def test_requested_eps_basis_is_respected():
    text, missing = report("基本 EPS 本益比 股價=TWD120", evidence())
    assert missing and " 倍" not in text


def test_inconsistent_cash_currency_blocks_ttm_proxy():
    facts = evidence()
    facts[PERIODS[0]]["fcf"]["currency"] = "USD"
    text, missing = report(DCF.replace("USD100million", "ttm_fcf"), facts)
    assert missing and "基準每股合理價" not in text


def test_explicit_fcf_is_labelled_proxy():
    text, missing = report(DCF.replace("fcfe", "fcf"))
    assert not missing and "代理" in text and "USD 100.00/股" in text


def test_duplicate_does_not_fall_back_to_reported_eps():
    text, missing = report("PE 股價=TWD120 近四季EPS=TWD12 ttm_eps=TWD10", evidence())
    assert missing and " 倍" not in text
