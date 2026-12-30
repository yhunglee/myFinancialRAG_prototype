from decimal import Decimal, localcontext
import pytest
from release_math import parse, intent, compute


def test_table_units_and_quarter():
    body = '(Unit: NT$ million, except for EPS) 1Q24 Amount a 1Q23 Amount YoY Inc. (Dec.) % 4Q23 Amount QoQ Inc. (Dec.) % Net sales 123,456 111,111 1 123,450 2 Gross profit 31,234 30,000 1 32,123 1 Income from operations 12,345 11,111 1 11,111 2 Income before tax 11,100 11,111 2 11,110 3 Net income 10,111 10,000 2 11,000 3 EPS (NT$) 1'
    assert parse('2330','2024Q1',body)['營收'] == Decimal('123456')
    for bad in [body.replace('NT$', 'US$'),body.replace('1Q24','2Q24'),body.replace('123,456 ',''),body+body]:
        assert '營收' not in parse('2330','2024Q1',bad)


def test_intent_limits():
    assert intent('台積電 2025Q4 淨利是多少？')
    for q in ('台積電 2025Q4 營收成長原因？','台積電 2025Q4 淨利預測是多少？','台積電 2025Q4 美元營收是多少？','台積電 2025Q4 至 2023Q3 營收季增率？','台積電 2025Q4 淨利趨勢','台積電與聯電 2025Q4 營收是多少？','台積電 2025Q4 營收多少億元？','台積電 2025Q4 營收與淨利是多少？'):
        assert not intent(q)


def test_explicit_sign_and_precision():
    with localcontext() as ctx:
        ctx.prec = 5
        assert compute('subtract',[Decimal('12.1'),Decimal('44.2')]) == Decimal('-32.1')
        assert compute('growth',[Decimal('1000001'),Decimal('1000000')]) == Decimal('0.0001')
        with pytest.raises(ValueError):
            compute('growth',[Decimal(12),Decimal(0)])

def test_premise(monkeypatch):
    import release_math as lib
    q='台積電 2024Q2 的淨利為 1,234 百萬美元，請用此金額計算每股淨利。'
    for valid in [q.replace('美元','新台幣'), q.replace('用此金額','用當季匯率換算後'), '本益比和每股盈餘如何計算？']:
        assert lib.premise(valid) is None
    monkeypatch.setattr(lib,'load',lambda *args:({'淨利':Decimal(1234)},'https://example.org'))
    assert '並非美元' in lib.explain(None,lib.premise(q))
    assert '並非美元' not in lib.explain(None,lib.premise(q.replace('1,234','12')))
