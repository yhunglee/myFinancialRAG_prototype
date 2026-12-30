from bench_attribution import hit, scope
from run_gold_graph import run_key


def test_fingerprint(tmp_path):
    (tmp_path/'tests').mkdir()
    (tmp_path/'tests/test_calculator_integration.py').write_bytes(b'')
    def key(label='local', versions=None):
        return run_key(b'suite',versions or {'current':['a']},label,tmp_path)
    original=key()
    assert original==key() and original!=key('other') and original!=key(versions={'current':['b']})
    (tmp_path/'module.py').write_bytes(b'changed')
    modified=key()
    assert original!=modified
    (tmp_path/'.financial_data').mkdir()
    (tmp_path/'.financial_data/market.sqlite3').write_bytes(b'new snapshot')
    assert modified!=key()


def test_quote_requires_document_page_and_complete_text():
    meta={'page':2,'source':'A'}
    ev={'page':2,'quote':'Market demand increased'}
    assert hit('Market demand  increased.',meta,ev,'A')
    assert not hit('Market demand',meta,ev,'A')
    assert not hit(ev['quote'],meta,ev,'B')
    assert not hit(ev['quote'],dict(meta,page=3),ev,'A')
    assert {'kind':'transcript'} in scope('聯發科 2024Q4 法說會內容？')['$and']
