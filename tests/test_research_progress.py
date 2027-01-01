from research_progress import Progress,ROUTES,describe


def test_no_raw_documents_or_user_input():
    state=dict(focused_contexts=[dict(text='secret')],question='secret',final_answer='secret',sufficient=True)
    assert '1 段' in describe('focused_call',state)
    for route in ROUTES:
        assert 'secret' not in describe(route,state)
    assert '無法核對' in describe('focused_call',dict(state,focused_contexts=[]))
    assert '未提供數值' in describe('market_math',{})


def test_progress_is_per_request():
    first,second=Progress(),Progress()
    first.record()
    assert '1 項' in first.finish({})
    assert '0 項' in second.finish({})
    assert '證據不足' in first.finish(dict(final_answer='secret',sufficient=False))
    assert 'secret' not in first.finish(dict(final_answer='secret'))
