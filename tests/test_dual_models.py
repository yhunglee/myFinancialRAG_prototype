import pytest
import dual_models as d
from focused_evidence import analyst_model


A=dict(identifier=d.A,modelKey=d.GEMMA,contextLength=16384,parallel=4)
B=dict(identifier=d.B,indexedModelIdentifier='bolt@community/repo/'+d.BOLT,
       modelKey='bolt@q4_k_m',contextLength=16384,parallel=1)


def test_opt_in(monkeypatch):
    monkeypatch.delenv('RAG_ANALYST_MODEL',raising=False)
    assert analyst_model(d.A)==d.A
    monkeypatch.setenv('RAG_ANALYST_MODEL','  ')
    assert analyst_model(d.A)==d.A
    monkeypatch.setenv('RAG_ANALYST_MODEL',d.B)
    assert analyst_model(d.A)==d.B


def test_exact_variant():
    other=dict(path='nano.gguf')
    assert d.resolve([dict(variants=[other,B])])==B['modelKey']
    for variants in ([other],[B,B]):
        with pytest.raises(RuntimeError):
            d.resolve([dict(variants=variants)])


@pytest.mark.parametrize('model',[dict(A,modelKey='other'),dict(B,indexedModelIdentifier='nano'),dict(A,identifier='user')])
def test_alias_conflict(model):
    with pytest.raises(RuntimeError):
        d.validate([model])


@pytest.mark.parametrize('existing,fail',[(True,False),(False,False),(False,True)])
def test_ownership(monkeypatch,existing,fail):
    active=[A] if existing else []
    cleanup=[]

    def fake(*args,data=False):
        if args==('ls',):
            return [B] if existing else []
        if args==('ls','--variants'):
            return [dict(variants=[B])]
        if args==('ps',):
            return active.copy()
        if args==('server','status'):
            return dict(running=existing,port=1234)
        if args[0]=='load':
            if args[3]==d.B and fail:
                raise RuntimeError('OOM')
            active.append(A if args[3]==d.A else B)
        elif args[:2]!=('server','start'):
            cleanup.append(args)

    monkeypatch.setattr(d,'lms',fake)
    with pytest.raises(RuntimeError,match='OOM' if fail else 'exit'):
        with d.session():
            raise RuntimeError('exit')
    expected=[('unload',d.B)] if existing else [('server','stop'),('unload',d.B),('unload',d.A)]
    assert cleanup==([('unload',d.A)] if fail else expected)
