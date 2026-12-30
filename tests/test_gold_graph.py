from run_gold_graph import signals


def test_number_is_not_a_verdict():
    row = dict(refuse=False, expected=dict(kind='numeric',value=-12.5,unit='%',abs_tol=0.005))
    result = signals(row,dict(answer='12.5%',sufficient=True))
    assert not result['mentioned_number']
    assert result['unit_mentioned']
    result = signals(row,dict(answer='-12.5 倍',sufficient=True))
    assert result['mentioned_number'] and not result['unit_mentioned']
    assert 'passed' not in result


def test_refusal_is_not_an_error():
    row = dict(refuse=True,expected=dict(kind='refusal'))
    assert not signals(row,dict(answer='',sufficient=False))['refusal_signal']
    assert signals(row,dict(answer='資料不足',sufficient=False))['refusal_signal']
