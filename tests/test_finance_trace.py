import pytest
from finance_trace import capture, used_contexts
from release_math import answer
from focused_evidence import Claim, verify


class View:
    def get(self, **kwargs):
        md = dict(ticker='2454',year=2025,quarter='Q3',kind='release',page=1,
                  revision='v1',source='url',chunk_index=3,published='2025-10-31')
        return dict(documents=['3Q25 consolidated revenue of NT$1,240 million. R&D expenses of NT$312 million.'],metadatas=[md])


def test_trace_is_scoped_and_uses_selected_field():
    task = ('value', [('2454','2025Q3','研發費用')])
    with capture() as trace:
        with capture() as inner:
            text = answer(View(), task)
        assert trace == {}
        assert text == answer(View(), task)
    assert trace == inner
    item, = trace['operands']
    assert item['value'] == '312' and item['metadata']['page'] == 1
    assert used_contexts(trace, '2025-10-31') == ['R&D expenses of NT$312 million']
    with pytest.raises(ValueError):
        used_contexts(trace, '2025-10-30')
    item['text'] = 'changed'
    with pytest.raises(ValueError):
        used_contexts(trace, None)


def test_quote_is_selected_not_first():
    text = 'Sales rose due to higher orders.'
    md = dict(ticker='2454',year=2025,quarter='Q3',page=2,source='url',revision='v1')
    with capture() as trace:
        verify(Claim(answer='訂單成長', passage=2, quote=text), [('other',md),(text,md)])
    assert used_contexts(trace,None) == [text]
    assert trace['operands'][0]['passage'] == 2

def test_used_evidence_cannot_substitute_a_different_page():
    from RAGAS_folder.trace_check import verified_texts
    view = View()
    with capture() as trace:
        answer(view, ('value', [('2454','2025Q3','研發費用')]))
    raw = view.get()
    row = dict(trace=trace, as_of=None, sufficient=True,
               contexts=[dict(text=raw['documents'][0], metadata=raw['metadatas'][0])])
    assert verified_texts(row) == ['R&D expenses of NT$312 million']
    row['contexts'][0]['metadata']['page'] = 2
    with pytest.raises(ValueError):
        verified_texts(row)


def test_no_fallback_to_candidates():
    from RAGAS_folder.trace_check import verified_texts
    result = dict(as_of=None, trace={}, contexts=[dict(text='candidate')], sufficient=False)
    assert verified_texts(result) == []
    result['sufficient'] = True
    with pytest.raises(ValueError):
        verified_texts(result)

def test_separate_used_from_original_budget():
    from RAGAS_folder.score_graph import sample
    md = dict(ticker='2454', year=2025, quarter='Q3', page=1, source='url', revision='v1')
    quote = 'The revenue rose due to growth in orders.'
    pairs = [(f'candidate {i}', md) for i in range(5)] + [(quote,md)]
    with capture() as trace:
        output = verify(Claim(answer='訂單成長', passage=6, quote=quote), pairs)
    row = dict(id='example', category='earnings_call', as_of=None, question='為何？',
               reference='不得補入', refuse=False)
    result = dict(row, answer=output, sufficient=True, trace=trace,
                  contexts=[dict(text=t,metadata=m) for t,m in pairs])
    assert sample(row,result)['retrieved_contexts'] == [t for t,_ in pairs[:5]]
    assert sample(row,result,used=True)['retrieved_contexts'] == [quote]
    result['contexts'][-1]['text'] = 'changed'
    with pytest.raises(ValueError):
        sample(row,result,used=True)


def test_market_snapshot_integrity():
    from finance_trace import record, digest
    from RAGAS_folder.trace_check import verified_texts
    md = dict(ticker='1234', available_at='2025-08-01')
    raw = dict(text='{"v": 10}',metadata=md)
    with capture() as trace:
        record('value',[dict(text=raw['text'],metadata=dict(md,page=None,revision=digest({'v':10})))],10,'倍')
    result = dict(as_of='2025-08-01',trace=trace,sufficient=True,contexts=[raw])
    assert verified_texts(result) == [raw['text']]
    raw['text'] = '{"v": 11}'
    with pytest.raises(ValueError):
        verified_texts(result)
