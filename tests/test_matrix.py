from RAGAS_folder.matrix import filters, retrieve
from RAGAS_folder.matrix_report import summary


def test_absent_usage_and_gpu_not_zero():
    record=dict(seconds=.1,chroma_reads=1,usage=[{}],peak_device_mib=None)
    result=summary([record,dict(record,error='offline')])
    assert result['answered']==result['errors']==1
    assert result['sampled_device_peak_mib'] is None and result['prompt_tokens'] is None
    assert result['mentioned_number_n']==0 and result['mentioned_number'] is None


def test_retrieve_empty_and_scope():
    class Empty:
        def query(self,**kwargs):
            return dict(documents=[[]],metadatas=[[]])
    q='聯發科 2024Q1 法說會中哪些產品受惠？'
    assert {'kind':'transcript'} in filters(q)['$and']
    for strategy in ('naive','advanced','agentic'):
        assert not retrieve(Empty(),q,[0.1],strategy)
