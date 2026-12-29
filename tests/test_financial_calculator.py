"""只提供原始數值，驗證公式、證據順序及拒算規則。"""
from decimal import Decimal
import pytest
import financial_calculator as calc


def data(*rows):
    return {f"E{i}": dict(evidence_id=f"E{i}", task_id=str(i), company=co,
                         period=period, topic=topic, answer=value)
            for i, (co, period, topic, value) in enumerate(rows, 1)}


A = ("甲", "2025Q4", "營收", "NT$1 billion")
B = ("乙", "2025Q4", "營收", "NT$250 million")
C = ("丙", "2025Q4", "營收", "新台幣 1 億")
BASE = ("甲", "2023Q4", "營收", "NT$250 million")
GROSS = ("甲", "2025Q4", "毛利", "NT$450 million")
OPERATING = ("甲", "2025Q4", "營業利益", "NT$210 million")
P = ("甲", "2025Q4", "毛利率", "40.5%")
Q = ("乙", "2025Q4", "毛利率", "35％")


@pytest.mark.parametrize("question,op,rows,expected,unit", [
    ("兩者差額", "difference", [A,B], "750", "million"),
    ("成長率", "growth_rate", [A,BASE], "300", "%"),
    ("甲營收是乙的幾倍", "ratio", [B,A], "4", "倍"),
    ("乙營收占甲營收多少", "percentage_of_total", [A,B], "25", "%"),
    ("合計", "sum", [A,B,C], "1350", "million"),
    ("平均", "average", [A,B,C], "450", "million"),
    ("毛利率差幾個百分點", "percentage_point_difference", [Q,P], "5.5", "百分點"),
    ("年複合成長率", "cagr", [A,BASE], "100", "%"),
    ("毛利率", "gross_margin", [A,GROSS], "45", "%"),
    ("營益率", "operating_margin", [OPERATING,A], "21", "%"),
])
def test_operations(question, op, rows, expected, unit):
    records = data(*rows)
    assert calc.detect(question) == op
    ids = calc.ordered_ids(op, records, question)
    result, = calc.calculate(op, records, ids, question)["calculation_results"]
    assert result["result"] == Decimal(expected)
    assert result["unit"] == unit and len(result["operands"]) == len(rows)
    assert unit in calc.render(result) and "計算式" in calc.render(result)


@pytest.mark.parametrize("op,rows", [
    ("ratio", [A, (*B[:3], "NT$0 million")]),
    ("percentage_of_total", [B, (*A[:3], "NT$0 million")]),
    ("cagr", [A, ("甲", "2025Q3", "營收", "NT$500 million")]),
    ("cagr", [A, (*BASE[:3], "NT$0 million")]),
    ("gross_margin", [B,GROSS]), ("gross_margin", [A,OPERATING]),
    ("operating_margin", [BASE,OPERATING]),
    ("sum", [A,A]), ("sum", [A, (*B[:3], "US$50 million")]),
    ("average", [A,GROSS]), ("percentage_point_difference", [P,(*Q[:3], "35% 或 36%")]),
])
def test_reject(op,rows):
    records = data(*rows)
    result = calc.calculate(op, records, list(records))
    assert result["calculation_error"] and not result["calculation_results"]


def test_direction_required():
    assert calc.ordered_ids("ratio", data(A,B), "那比率呢？") is None
    assert calc.ordered_ids("percentage_of_total", data(A,B), "甲和乙的占比") is None
    assert calc.detect("比較甲和乙的毛利率") is None


def test_combined_share():
    question = "乙占兩者合計多少？"
    records = data(A,B)
    op = calc.detect(question)
    result, = calc.calculate(op, records, calc.ordered_ids(op, records, question), question)["calculation_results"]
    assert result["result"] == 20
    assert "250 ÷ (250 + 1,000)" in calc.render(result)
