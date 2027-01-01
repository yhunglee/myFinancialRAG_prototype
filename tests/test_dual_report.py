from RAGAS_folder.dual_report import matched,summary


def test_different_requests_or_sources_are_not_pairs():
    row=dict(request_hash='x',contexts=[{'text':'a','metadata':{'revision':'v1'}}])
    assert matched(row,row.copy())
    assert not matched(row,None)
    assert not matched(row,dict(row,request_hash='y'))
    assert not matched(row,dict(row,contexts=[{'text':'a','metadata':{'revision':'v2'}}]))
    assert not matched({}, {})


def test_quote_only_in_answer_is_not_citation():
    gold={'F201':{'evidence':[{'quote':'This is a source.'}]}}
    row=dict(id='F201',answer='This is a source.',seconds=1,chinese_with_quote=False,
             output=12,prompt=25,end_to_end_tps=10)
    result=summary([row,dict(row,answer='中文：「This is a   source.」',seconds=5,chinese_with_quote=True)],gold)
    assert result['reference_quote']==result['chinese_quote']==1
    assert result['n']==2 and result['p50']==3 and result['p95']==5
    assert result['output_tokens']==24 and result['prompt_tokens']==50
    assert summary([],gold)=={'n':0}
