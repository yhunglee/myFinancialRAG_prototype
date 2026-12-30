import asyncio
from multi_research import plan, reconcile, dated, synthesize
from quarterly_research import research, route


def test_plan_source_selection():
    assert plan('聯電整合研究 2025Q4 營收及估值') == ['filings','valuation']
    assert plan('2024Q2 聯發科整合研究 法說會') == ['filings','calls']
    assert route({'question':'聯發科整合研究 2025Q4'}) == 'quarterly_research'


def test_temporal_ceiling(monkeypatch):
    monkeypatch.setenv('RAG_AS_OF', '2024-12-31')
    assert dated('截至 2025-02-03') == '2024-12-31'
    assert dated('截至 2023-12-20') == '2023-12-20'


def test_same_month_not_same_quarter():
    points = [dict(period=f'2025-{i:02}', monthly_revenue_twd_thousands=1000) for i in range(10,13)]
    assert reconcile('2025Q4', '3', points) == 0
    assert reconcile('2025Q4', '3', points[:-1]) is None
    assert reconcile('2025Q4', '3', points + points[:1]) is None
    assert reconcile('2025Q4', '3', points[1:] + [dict(period='2025-09', monthly_revenue_twd_thousands=1000)]) is None


def test_dont_claim_agreement():
    rows = [dict(period='2026-11',monthly_revenue_twd_thousands=100,source='monthly_revenue',
                 available_at='2026-12-30',source_url='TWSE')]
    output, missing = synthesize('2025Q4','10',rows,['monthly_revenue'])
    assert '2026-11' in str(output) and missing and '一致' not in str(output)


def test_invalid_date_rejected():
    result = asyncio.run(research({'question':'聯發科 2025Q4 整合研究 截至 2026-13-01'}, None))
    assert not result['sufficient'] and '日期' in result['final_answer']
