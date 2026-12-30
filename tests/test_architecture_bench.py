from architecture_bench import bm25, rerank, decode, evaluate


def test_lexical_fusion():
    docs = ['interest expense', 'net revenue NT$1 billion', 'net profit']
    assert bm25('revenue', docs)[0] == 1
    assert bm25('missing', docs) == []
    assert sorted(rerank([0,1,2],[1,2],3)) == [0,1,2]
    assert rerank([0,1,2],[1,2],1) == [1]


def test_period_and_company():
    assert decode('台積電 2024Q2 營收是多少？') == ('2330','2024Q2')
    assert decode('台積電和聯發科 2024Q2 營收') is None
    assert decode('台積電 2024Q2 至 2024Q3 營收') is None


def test_evaluation_rejects_unit_or_time_leak():
    gold = dict(period='2025Q4', ticker='2330', value='1', unit='billion')
    out = dict(period='2025Q4', ticker='2330', million='1000', citation='source', leaked=False)
    assert evaluate(gold,out)
    for change in [dict(million='1'), dict(period='2024Q4'),dict(ticker='2454'), dict(citation=''),dict(leaked=True)]:
        assert not evaluate(gold, out | change)
