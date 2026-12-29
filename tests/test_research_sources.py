import asyncio

from quarterly_research import research, route
from management_analysis import _statements


def test_unknown_speaker_not_a_forecast():
    assert not list(_statements('We expect revenue to double.', {'kind': 'transcript'}))


def test_snapshot_ceiling(monkeypatch):
    import financial_market
    monkeypatch.setenv('RAG_AS_OF', '2024-01-01')
    seen = []
    monkeypatch.setattr(financial_market, 'lookup', lambda db, ticker, day: seen.append((ticker, day)) or [])
    state = {'question': '台積電 TWSE 快照 2026-12-30'}
    assert route(state) == 'quarterly_research'
    result = asyncio.run(research(state, None))
    assert not result['sufficient'] and seen == [('2330', '2024-01-01')]


def test_snapshot_no_invalid_date_fallback():
    result = asyncio.run(research({'question': '台積電 TWSE 快照 2024-02-31'}, None))
    assert not result['sufficient'] and '日期' in result['final_answer']


def test_transcript_missing_period():
    class Collection:
        def get(self, **kwargs):
            return {'documents': ['AI demand is growing.'], 'metadatas': [dict(ticker='2454', year=2025, quarter='Q4',
                    kind='transcript', source='official', page=3, chunk_index=1)]}
    state = {'question': '聯發科 2025Q3 至 2025Q4 法說會逐字稿：AI'}
    result = asyncio.run(research(state, Collection()))
    assert 'AI demand' in result['final_answer'] and '2025Q3' in str(result['missing_information'])
    assert 'official' in result['final_answer'] and not result['sufficient']
