import pytest
import financial_market as market
from market_math import intent, answer


def test_history_and_company(tmp_path,monkeypatch):
    db=tmp_path/'market.db'
    raw=dict(Date='1130102',Name='甲',Code='1234',PEratio='20',PBratio='2',DividendYield='0')
    monkeypatch.setattr(market,'_fetch',lambda url:[raw,dict(raw,Name='乙',Code='5678',PEratio='35')])
    monkeypatch.setattr(market,'_today',lambda:'2024-01-03')
    market.sync(db,'valuation')
    task=intent('甲 2024-01-02 的本益比是多少倍？')
    assert '20.0 倍' in answer(task,'2024-01-03',db)
    with pytest.raises(ValueError):
        answer(task,'2024-01-02',db)
    with pytest.raises(ValueError):
        answer(intent('甲（5678）2024-01-02 的本益比是多少倍？'),'2024-01-03',db)
    with pytest.raises(ValueError):
        answer(intent('甲 2024-01-01 本益比多少倍？'),'2024-01-03',db)
    assert '5678 較高，前列減後列：-15.0 倍' in answer(intent('2024-01-02 乙與甲誰的本益比較高？甲減乙差多少？'),'2024-01-03',db)


def test_unsupported():
    assert intent('請查一下 2026-12-29 收盤後，台積電的 P/B 是幾倍？') == ('value','2026-12-29','股價淨值比',['台積電'])
    assert not intent('截至 2026-12-29 台積電的 P/B 是幾倍？')
    assert not intent('甲2024年5月營收比2月增減多少？')
    assert not intent('甲2024-01-01本益比多少%？')
    assert not intent('甲2024-01-01本益比多少倍？為什麼？')
