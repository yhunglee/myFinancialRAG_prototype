import pytest
from focused_evidence import scope, expand, Claim, verify


def test_scope_partner():
    assert {'ticker':'2454'} in scope('聯發科 2024Q1 法說會中 NVIDIA 貢獻什麼？')['$and']
    assert not scope('聯發科與台積電 2024Q1 法說會中誰談 AI？')
    assert not scope('聯發科 2024Q1 至 2024Q3 法說會中談了什麼？')


def test_no_cross_page_or_version():
    md=dict(page=2,revision='A',chunk_index=9,ticker='2454',year=2024,quarter='Q1',source='https://example.org')
    pair=('hello'+'a'*120,md)
    for changed in [dict(page=1),dict(revision='B')]:
        assert list(expand([pair],[('a'*120+'end',dict(md,chunk_index=10,**changed))]))==[pair]
    assert '2454' in verify(Claim(quote='a'*25,answer='ok',passage=1),[pair])
    with pytest.raises(ValueError):
        verify(Claim(quote='not from the original text',answer='bad',passage=1),[pair])
