import pytest
from RAGAS_folder.score_graph import sample
from run_gold_graph import TraceSnapshot


def test_real_contexts_only():
    row=dict(id='F001',question='Q',category='test',as_of='2024-01-01',reference='gold',refuse=False)
    result=dict(row,answer='A')
    assert sample(row,result)['retrieved_contexts']==[]
    result['contexts']=[dict(text=str(i),metadata=dict(revision=i//6,published='2023-01-01')) for i in range(8)]
    assert sample(row,result)['retrieved_contexts']==['0','6','1','7','2']
    for published in [None,'2024-01-02']:
        result['contexts'][-1]['metadata']['published']=published
        with pytest.raises(ValueError):
            sample(row,result)
    with pytest.raises(ValueError):
        sample(row,dict(result,question='other'))


def test_trace_dedup_and_date():
    view=object.__new__(TraceSnapshot)
    view.day='2024-01-02'
    view.contexts={}
    md=dict(revision='r',chunk_index=3,published='2024-01-02')
    view.record(['doc','doc'],[md,md])
    assert len(view.contexts)==1
    with pytest.raises(ValueError):
        view.record(['future'],[dict(md,published='2024-01-03')])
